"""Practice shop + payment API served by TestPilot itself under /mock-api.

Demo login: demo@testpilot.dev / Demo@123
Test cards: 4111111111111111 approves, 4000000000000002 declines,
CVV must be 3 digits, expiry MM/YY must not be in the past.
Data lives in memory only and resets when the app restarts.
"""
import re
import secrets
from datetime import datetime

from fastapi import Header, Request
from fastapi.responses import JSONResponse
from nicegui import app

DEMO_EMAIL = 'demo@testpilot.dev'
DEMO_PASSWORD = 'Demo@123'
APPROVE_CARD = '4111111111111111'
DECLINE_CARD = '4000000000000002'

_tokens: set = set()
_orders: dict = {}
_carts: dict = {}          # token -> {product_id: qty}
PRODUCTS = [
    {'id': 'P101', 'name': 'Personal Loan Processing Fee', 'price': 499.0},
    {'id': 'P102', 'name': 'Credit Card Annual Fee', 'price': 999.0},
    {'id': 'P103', 'name': 'Credit Score Report', 'price': 299.0},
]


def _error(status: int, message: str, **extra):
    return JSONResponse({'status': 'ERROR', 'message': message, **extra}, status_code=status)


def _authorized(authorization: str | None) -> bool:
    return bool(authorization) and authorization.startswith('Bearer ') and authorization[7:] in _tokens


async def _json(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@app.get('/mock-api')
def mock_index():
    return {
        'name': 'TestPilot mock payment API',
        'login': {'email': DEMO_EMAIL, 'password': DEMO_PASSWORD},
        'cards': {'approve': APPROVE_CARD, 'decline': DECLINE_CARD},
        'endpoints': ['POST /mock-api/auth/login', 'GET /mock-api/products', 'POST /mock-api/cart/items',
                      'GET /mock-api/cart', 'DELETE /mock-api/cart', 'POST /mock-api/cart/checkout',
                      'POST /mock-api/orders', 'GET /mock-api/orders/{id}', 'POST /mock-api/orders/{id}/pay'],
    }


@app.post('/mock-api/auth/login')
async def mock_login(request: Request):
    data = await _json(request)
    if not data.get('email') or not data.get('password'):
        return _error(400, 'email and password are required')
    if data['email'] != DEMO_EMAIL or data['password'] != DEMO_PASSWORD:
        return _error(401, 'Invalid email or password')
    token = secrets.token_hex(16)
    _tokens.add(token)
    return {'status': 'OK', 'token': token, 'user': {'email': DEMO_EMAIL, 'name': 'Demo Tester'}}


def _token(authorization: str | None) -> str:
    return authorization[7:]


def _cart_view(token: str) -> dict:
    by_id = {p['id']: p for p in PRODUCTS}
    items = [{'product_id': pid, 'name': by_id[pid]['name'], 'price': by_id[pid]['price'], 'qty': qty,
              'line_total': round(by_id[pid]['price'] * qty, 2)}
             for pid, qty in _carts.get(token, {}).items()]
    return {'items': items, 'count': sum(i['qty'] for i in items), 'total': round(sum(i['line_total'] for i in items), 2)}


@app.get('/mock-api/products')
def mock_products():
    return {'status': 'OK', 'products': PRODUCTS}


@app.post('/mock-api/cart/items')
async def mock_add_to_cart(request: Request, authorization: str | None = Header(default=None)):
    if not _authorized(authorization):
        return _error(401, 'Missing or invalid Bearer token')
    data = await _json(request)
    product_id = str(data.get('product_id', ''))
    if product_id not in {p['id'] for p in PRODUCTS}:
        return _error(404, f'Product {product_id or "(missing)"} not found')
    try:
        qty = int(data.get('qty', 1))
    except (TypeError, ValueError):
        qty = 0
    if qty < 1:
        return _error(400, 'qty must be 1 or more')
    cart = _carts.setdefault(_token(authorization), {})
    cart[product_id] = cart.get(product_id, 0) + qty
    return JSONResponse({'status': 'OK', 'message': 'Added to cart', 'cart': _cart_view(_token(authorization))}, status_code=201)


@app.get('/mock-api/cart')
def mock_view_cart(authorization: str | None = Header(default=None)):
    if not _authorized(authorization):
        return _error(401, 'Missing or invalid Bearer token')
    return {'status': 'OK', **_cart_view(_token(authorization))}


@app.delete('/mock-api/cart')
def mock_clear_cart(authorization: str | None = Header(default=None)):
    if not _authorized(authorization):
        return _error(401, 'Missing or invalid Bearer token')
    _carts.pop(_token(authorization), None)
    return {'status': 'OK', 'message': 'Cart cleared', **_cart_view(_token(authorization))}


@app.post('/mock-api/cart/checkout')
def mock_checkout(authorization: str | None = Header(default=None)):
    if not _authorized(authorization):
        return _error(401, 'Missing or invalid Bearer token')
    cart = _cart_view(_token(authorization))
    if not cart['items']:
        return _error(400, 'Cart is empty')
    order_id = f'ORD-{len(_orders) + 1001}'
    _orders[order_id] = {'order_id': order_id, 'amount': cart['total'], 'currency': 'INR',
                         'items': [{'name': i['name'], 'price': i['price'], 'qty': i['qty']} for i in cart['items']],
                         'status': 'CREATED', 'created_at': datetime.now().isoformat(timespec='seconds')}
    _carts.pop(_token(authorization), None)
    return JSONResponse({'status': 'OK', **_orders[order_id]}, status_code=201)


@app.post('/mock-api/orders')
async def mock_create_order(request: Request, authorization: str | None = Header(default=None)):
    if not _authorized(authorization):
        return _error(401, 'Missing or invalid Bearer token')
    data = await _json(request)
    items = data.get('items') or []
    try:
        amount = round(sum(float(i.get('price', 0)) * int(i.get('qty', 1)) for i in items), 2) if items else float(data.get('amount', 0))
    except (TypeError, ValueError, AttributeError):
        return _error(400, 'items must be a list of {name, price, qty}')
    if amount <= 0:
        return _error(400, 'Order amount must be greater than 0')
    order_id = f'ORD-{len(_orders) + 1001}'
    _orders[order_id] = {'order_id': order_id, 'amount': amount, 'currency': data.get('currency', 'INR'),
                         'items': items, 'status': 'CREATED', 'created_at': datetime.now().isoformat(timespec='seconds')}
    return JSONResponse({'status': 'OK', **_orders[order_id]}, status_code=201)


@app.get('/mock-api/orders/{order_id}')
def mock_get_order(order_id: str, authorization: str | None = Header(default=None)):
    if not _authorized(authorization):
        return _error(401, 'Missing or invalid Bearer token')
    if order_id not in _orders:
        return _error(404, f'Order {order_id} not found')
    return {'status': 'OK', **_orders[order_id]}


@app.post('/mock-api/orders/{order_id}/pay')
async def mock_pay(order_id: str, request: Request, authorization: str | None = Header(default=None)):
    if not _authorized(authorization):
        return _error(401, 'Missing or invalid Bearer token')
    order = _orders.get(order_id)
    if not order:
        return _error(404, f'Order {order_id} not found')
    if order['status'] == 'PAID':
        return _error(409, 'Order is already paid', order_id=order_id)
    data = await _json(request)
    card = re.sub(r'\D', '', str(data.get('card_number', '')))
    cvv = str(data.get('card_cvv', ''))
    expiry = str(data.get('card_expiry', ''))
    if not card or not data.get('card_holder'):
        return _error(400, 'card_holder and card_number are required')
    if not re.fullmatch(r'\d{3}', cvv):
        return _error(400, 'Invalid CVV: must be 3 digits')
    match = re.fullmatch(r'(\d{2})/(\d{2})', expiry)
    if not match or not 1 <= int(match.group(1)) <= 12:
        return _error(400, 'Invalid expiry: use MM/YY')
    month, year = int(match.group(1)), 2000 + int(match.group(2))
    now = datetime.now()
    if (year, month) < (now.year, now.month):
        return _error(400, 'Card expired')
    if card == DECLINE_CARD:
        order['status'] = 'PAYMENT_FAILED'
        return JSONResponse({'status': 'DECLINED', 'message': 'Card declined by issuer', 'order_id': order_id}, status_code=402)
    if card != APPROVE_CARD:
        return JSONResponse({'status': 'DECLINED', 'message': 'Unknown test card. Use 4111111111111111 or 4000000000000002',
                             'order_id': order_id}, status_code=402)
    order['status'] = 'PAID'
    order['payment_id'] = f'PAY-{secrets.token_hex(4).upper()}'
    order['card_last4'] = card[-4:]
    return {'status': 'OK', 'payment_status': 'SUCCESS', 'order_id': order_id, 'payment_id': order['payment_id'],
            'amount': order['amount'], 'card_last4': card[-4:]}
