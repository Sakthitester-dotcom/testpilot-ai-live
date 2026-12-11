"""API Lab collections per user and project: saved requests, flows and variables.

Variables whose names look secret (token, password, card..., cvv, otp) are never saved;
they live only in the open page.
"""
import copy
import json
import re

from nicegui import app

from app.api_lab.engine import SENSITIVE, new_request

DEFAULT_PROJECT = '(no project)'


def _key(email: str) -> str:
    return f'api:{email or "unknown"}'


def load_collection(email: str, project: str) -> dict:
    data = app.storage.general.get(_key(email), {}).get(project or DEFAULT_PROJECT, {})
    return {
        'requests': copy.deepcopy(data.get('requests', [])),
        'flows': copy.deepcopy(data.get('flows', {})),
        'variables': dict(data.get('variables', {})),
    }


def save_collection(email: str, project: str, collection: dict) -> None:
    everything = dict(app.storage.general.get(_key(email), {}))
    everything[project or DEFAULT_PROJECT] = {
        'requests': collection.get('requests', []),
        'flows': collection.get('flows', {}),
        'variables': {k: v for k, v in collection.get('variables', {}).items() if k and not SENSITIVE.search(k)},
    }
    app.storage.general[_key(email)] = everything


def move_secrets_to_variables(request: dict, variables: dict) -> list:
    """Replaces literal secret values in a JSON body with {{key}} variables before saving."""
    moved = []
    if request.get('body_type') != 'json' or not (request.get('body') or '').strip():
        return moved
    try:
        body = json.loads(request['body'])
    except ValueError:
        return moved

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    walk(value)
                elif SENSITIVE.search(key) and isinstance(value, (str, int)) and not re.fullmatch(r'\{\{.*\}\}', str(value)):
                    variables[key] = str(value)
                    node[key] = '{{' + key + '}}'
                    moved.append(key)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(body)
    if moved:
        request['body'] = json.dumps(body, indent=2)
    return moved


def payment_demo(base_url: str) -> dict:
    """A ready-made collection + flow for the built-in mock payment API."""
    def req(name, method, url, body=None, tests=(), extract=(), bearer=True):
        r = new_request(name)
        r.update(method=method, url=url)
        if body is not None:
            r.update(body_type='json', body=json.dumps(body, indent=2))
        if bearer:
            r['auth'] = {'type': 'bearer', 'token': '{{token}}', 'key': '', 'value': ''}
        r['tests'] = [dict(kind=k, path=p, expected=e) for k, p, e in tests]
        r['extract'] = [dict(var=v, path=p) for v, p in extract]
        return r

    card = {'card_holder': '{{card_holder}}', 'card_number': '{{card_number}}',
            'card_cvv': '{{card_cvv}}', 'card_expiry': '{{card_expiry}}'}
    requests = [
        req('Login', 'POST', '{{base_url}}/auth/login', {'email': '{{email}}', 'password': '{{password}}'},
            tests=[('Status code is', '', '200'), ('JSON field exists', 'token', ''), ('Time below (ms)', '', '2000')],
            extract=[('token', 'token')], bearer=False),
        req('Create order', 'POST', '{{base_url}}/orders',
            {'items': [{'name': 'Processing fee', 'price': 499, 'qty': 1}], 'currency': 'INR'},
            tests=[('Status code is', '', '201'), ('JSON field equals', 'status', 'CREATED'), ('JSON field equals', 'amount', '499.0')],
            extract=[('order_id', 'order_id')]),
        req('Pay order', 'POST', '{{base_url}}/orders/{{order_id}}/pay', card,
            tests=[('Status code is', '', '200'), ('JSON field equals', 'payment_status', 'SUCCESS'),
                   ('JSON field exists', 'payment_id', '')],
            extract=[('payment_id', 'payment_id')]),
        req('Get order status', 'GET', '{{base_url}}/orders/{{order_id}}',
            tests=[('Status code is', '', '200'), ('JSON field equals', 'status', 'PAID'),
                   ('JSON field equals', 'payment_id', '{{payment_id}}')]),
        req('Pay with declined card', 'POST', '{{base_url}}/orders/{{order_id}}/pay',
            dict(card, card_number='{{declined_card}}'),
            tests=[('Status code is', '', '402'), ('JSON field equals', 'status', 'DECLINED')]),
        req('Pay with invalid CVV', 'POST', '{{base_url}}/orders/{{order_id}}/pay', dict(card, card_cvv='12'),
            tests=[('Status code is', '', '400'), ('JSON field contains', 'message', 'CVV')]),
        req('Pay without token', 'POST', '{{base_url}}/orders/{{order_id}}/pay', card,
            tests=[('Status code is', '', '401')], bearer=False),
        req('Clear cart', 'DELETE', '{{base_url}}/cart',
            tests=[('Status code is', '', '200'), ('JSON field equals', 'count', '0')]),
        req('List products', 'GET', '{{base_url}}/products',
            tests=[('Status code is', '', '200'), ('JSON field exists', 'products[0].id', '')],
            extract=[('product_id', 'products[0].id'), ('product_name', 'products[0].name'),
                     ('product_price', 'products[0].price')], bearer=False),
        req('Add to cart', 'POST', '{{base_url}}/cart/items', {'product_id': '{{product_id}}', 'qty': 1},
            tests=[('Status code is', '', '201'), ('JSON field equals', 'cart.items[0].product_id', '{{product_id}}'),
                   ('JSON field equals', 'cart.count', '1')]),
        req('View cart', 'GET', '{{base_url}}/cart',
            tests=[('Status code is', '', '200'), ('JSON field equals', 'items[0].name', '{{product_name}}'),
                   ('JSON field equals', 'total', '{{product_price}}')]),
        req('Checkout cart', 'POST', '{{base_url}}/cart/checkout',
            tests=[('Status code is', '', '201'), ('JSON field equals', 'status', 'CREATED'),
                   ('JSON field equals', 'amount', '{{product_price}}')],
            extract=[('order_id', 'order_id')]),
    ]
    return {
        'requests': requests,
        'flows': {
            'Cart to payment flow': ['Login', 'Clear cart', 'List products', 'Add to cart', 'View cart',
                                     'Checkout cart', 'Pay order', 'Get order status'],
            'Payment success flow': ['Login', 'Create order', 'Pay order', 'Get order status'],
            'Payment negative flow': ['Login', 'Create order', 'Pay with declined card', 'Create order',
                                      'Pay with invalid CVV', 'Pay without token'],
        },
        'variables': {'base_url': base_url, 'email': 'demo@testpilot.dev'},
        'session_secrets': {'password': 'Demo@123', 'card_holder': 'Demo Tester', 'card_number': '4111111111111111',
                            'card_cvv': '123', 'card_expiry': '12/30', 'declined_card': '4000000000000002'},
    }
