"""Postman-style request engine for API Lab."""
import json
import re
import time

import httpx

SENSITIVE = re.compile(r'card|cvv|cvc|pin|pass|otp|expiry|secret|token|authorization|api[-_]?key', re.IGNORECASE)
VARIABLE = re.compile(r'\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}')
TEST_KINDS = ['Status code is', 'JSON field equals', 'JSON field contains', 'JSON field exists',
              'Body contains', 'Time below (ms)']

TRANSPORT = None   # tests can plug in an ASGI transport


def new_request(name: str = 'New request') -> dict:
    return {
        'name': name, 'method': 'GET', 'url': '',
        'params': [], 'headers': [], 'body_type': 'none', 'body': '', 'form': [],
        'auth': {'type': 'none', 'token': '', 'key': '', 'value': ''},
        'tests': [{'kind': 'Status code is', 'path': '', 'expected': '200'}],
        'extract': [],
    }


def substitute(text, variables: dict, missing: set | None = None) -> str:
    def repl(match):
        key = match.group(1)
        if key in variables and variables[key] not in (None, ''):
            return str(variables[key])
        if missing is not None:
            missing.add(key)
        return match.group(0)
    return VARIABLE.sub(repl, '' if text is None else str(text))


def json_path(data, path: str):
    """Simple paths: token, user.email, items[0].name, data.items.0.price"""
    current = data
    for part in re.findall(r'[^.\[\]]+', path or ''):
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                raise KeyError(path)
        elif isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise KeyError(path)
    return current


def mask_value(key: str, value) -> str:
    text = str(value)
    if not SENSITIVE.search(key or ''):
        return text
    if key and key.lower() == 'authorization' and ' ' in text:
        scheme, _, secret = text.partition(' ')
        return f'{scheme} •••{secret[-4:]}' if len(secret) > 4 else f'{scheme} ••••'
    return '•' * max(0, len(text) - 4) + text[-4:] if len(text) > 4 else '•' * len(text)


def mask_json(data):
    if isinstance(data, dict):
        return {k: (mask_value(k, v) if SENSITIVE.search(k) and not isinstance(v, (dict, list)) else mask_json(v))
                for k, v in data.items()}
    if isinstance(data, list):
        return [mask_json(v) for v in data]
    return data


def mask_text(text: str) -> str:
    try:
        return json.dumps(mask_json(json.loads(text)), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        return re.sub(r'\b\d{12,19}\b', lambda m: '•' * (len(m.group()) - 4) + m.group()[-4:], text or '')


def build(request: dict, variables: dict) -> dict:
    """Resolve variables. Returns the concrete request (with 'missing' variables listed)."""
    missing: set = set()
    method = request.get('method', 'GET').upper()
    url = substitute(request.get('url', ''), variables, missing).strip()
    params = {substitute(r['key'], variables, missing): substitute(r['value'], variables, missing)
              for r in request.get('params', []) if r.get('key') and r.get('on', True)}
    headers = {substitute(r['key'], variables, missing): substitute(r['value'], variables, missing)
               for r in request.get('headers', []) if r.get('key') and r.get('on', True)}
    auth = request.get('auth') or {}
    if auth.get('type') == 'bearer' and auth.get('token'):
        headers['Authorization'] = 'Bearer ' + substitute(auth['token'], variables, missing)
    elif auth.get('type') == 'apikey' and auth.get('key'):
        headers[substitute(auth['key'], variables, missing)] = substitute(auth.get('value', ''), variables, missing)
    body_type = request.get('body_type', 'none')
    content = None
    form = None
    if body_type == 'json' and (request.get('body') or '').strip():
        content = substitute(request['body'], variables, missing)
        headers.setdefault('Content-Type', 'application/json')
    elif body_type == 'form':
        form = {substitute(r['key'], variables, missing): substitute(r['value'], variables, missing)
                for r in request.get('form', []) if r.get('key') and r.get('on', True)}
    return {'method': method, 'url': url, 'params': params, 'headers': headers,
            'body_type': body_type, 'content': content, 'form': form, 'missing': sorted(missing)}


async def send(request: dict, variables: dict, timeout: float = 30.0) -> dict:
    built = build(request, variables)
    result = {'request': built, 'status': None, 'time_ms': 0, 'size': 0, 'headers': {}, 'body': '',
              'json': None, 'error': '', 'tests': [], 'extracted': {}, 'passed': False}
    if built['missing']:
        result['error'] = 'Missing variable(s): ' + ', '.join(built['missing'])
        return result
    if not built['url'].startswith(('http://', 'https://')):
        result['error'] = 'URL must start with http:// or https://'
        return result
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, transport=TRANSPORT) as client:
            response = await client.request(
                built['method'], built['url'], params=built['params'] or None, headers=built['headers'],
                content=built['content'], data=built['form'],
            )
    except httpx.TimeoutException:
        result['error'] = f'Timed out after {timeout:.0f}s'
        return result
    except httpx.HTTPError as exc:
        result['error'] = f'Could not connect: {exc}'
        return result
    result['time_ms'] = round((time.perf_counter() - started) * 1000)
    result['status'] = response.status_code
    result['headers'] = dict(response.headers)
    result['size'] = len(response.content)
    result['body'] = response.text
    try:
        result['json'] = response.json()
    except ValueError:
        result['json'] = None
    result['tests'] = run_tests(request.get('tests', []), result, variables)
    for rule in request.get('extract', []):
        if rule.get('var') and rule.get('path') and result['json'] is not None:
            try:
                value = json_path(result['json'], rule['path'])
                result['extracted'][rule['var']] = value if isinstance(value, str) else json.dumps(value)
            except KeyError:
                result['tests'].append({'name': f'Extract {rule["var"]} from {rule["path"]}', 'passed': False,
                                        'message': f'"{rule["path"]}" not found in the response'})
    result['passed'] = all(t['passed'] for t in result['tests'])
    return result


def run_tests(tests: list, result: dict, variables: dict) -> list:
    outcomes = []
    for test in tests:
        kind = test.get('kind', '')
        path = substitute(test.get('path', ''), variables)
        expected = substitute(test.get('expected', ''), variables)
        passed, message = False, ''
        try:
            if kind == 'Status code is':
                passed = str(result['status']) == expected.strip()
                message = f'status {result["status"]}' + ('' if passed else f', expected {expected}')
                name = f'Status code is {expected}'
            elif kind == 'Time below (ms)':
                passed = result['time_ms'] < float(expected)
                message = f'{result["time_ms"]} ms'
                name = f'Response time below {expected} ms'
            elif kind == 'Body contains':
                passed = expected in (result['body'] or '')
                message = '' if passed else 'text not found in body'
                name = f'Body contains "{expected}"'
            else:
                if result['json'] is None:
                    raise KeyError('response is not JSON')
                value = json_path(result['json'], path)
                shown = value if isinstance(value, str) else json.dumps(value)
                if kind == 'JSON field exists':
                    passed, name = True, f'{path} exists'
                elif kind == 'JSON field equals':
                    passed = str(shown) == expected
                    name = f'{path} equals "{expected}"'
                    message = '' if passed else f'actual: "{mask_value(path, shown)}"'
                elif kind == 'JSON field contains':
                    passed = expected in str(shown)
                    name = f'{path} contains "{expected}"'
                    message = '' if passed else f'actual: "{mask_value(path, shown)}"'
                else:
                    name, message = kind or 'Unknown check', 'unknown check type'
        except KeyError as exc:
            name = f'{path} {kind.replace("JSON field ", "")} {expected}'.strip()
            message = f'not found: {exc}'
        except ValueError:
            name, message = f'{kind} {expected}', 'expected value must be a number'
        outcomes.append({'name': name, 'passed': passed, 'message': message})
    return outcomes


def describe_request(built: dict) -> str:
    """Masked, human-readable request for logs and bug reports."""
    lines = [f'{built["method"]} {built["url"]}']
    if built.get('params'):
        lines.append('Params: ' + ', '.join(f'{k}={mask_value(k, v)}' for k, v in built['params'].items()))
    for key, value in (built.get('headers') or {}).items():
        lines.append(f'{key}: {mask_value(key, value)}')
    if built.get('content'):
        lines.append('Body: ' + mask_text(built['content']))
    if built.get('form'):
        lines.append('Form: ' + ', '.join(f'{k}={mask_value(k, v)}' for k, v in built['form'].items()))
    return '\n'.join(lines)
