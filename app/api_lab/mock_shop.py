"""Practice web shop served by TestPilot under /mock-shop (for Browser Lab).

Login → Products → Cart → Checkout → Payment → Order confirmation.
Shares products, orders and test cards with the mock API (/mock-api).

PLANTED BUG (on purpose, for practising bug reports):
the cart line total ignores the quantity (2 × ₹499 shows ₹499 instead of ₹998).
"""
import html
import re
import secrets
from datetime import datetime
from urllib.parse import parse_qs, quote

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
from nicegui import app

from app.api_lab.mock_payment import (APPROVE_CARD, DECLINE_CARD, DEMO_EMAIL, DEMO_PASSWORD, PRODUCTS,
                                      _orders, _tokens)

COOKIE = 'tp_shop'
_shop_carts: dict = {}      # session -> {product_id: qty}
_shop_address: dict = {}    # session -> address dict

STYLE = """
body{font-family:system-ui,Segoe UI,Roboto,sans-serif;margin:0;background:#F7F4F2;color:#2D2A32}
header{background:#264653;color:#fff;padding:14px 28px;display:flex;gap:24px;align-items:center}
header b{font-size:20px;margin-right:auto} header a{color:#fff;text-decoration:none;font-weight:600}
main{max-width:880px;margin:28px auto;padding:0 20px}
.card{background:#fff;border:1px solid #E5E0DC;border-radius:12px;padding:22px;margin-bottom:16px}
h1{font-size:26px;margin:0 0 16px} label{display:block;font-weight:600;margin:12px 0 4px}
input{width:100%;box-sizing:border-box;padding:10px;border:1px solid #CFC8C2;border-radius:8px;font-size:15px}
button{background:#E76F51;color:#fff;border:0;border-radius:8px;padding:11px 22px;font-size:15px;font-weight:700;cursor:pointer;margin-top:16px}
.products{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:16px}
.price{font-size:20px;font-weight:800;color:#264653} .qty{width:80px}
table{width:100%;border-collapse:collapse} td,th{padding:10px;border-bottom:1px solid #EEE;text-align:left}
.msg{padding:12px 16px;border-radius:8px;margin-bottom:16px;font-weight:600}
.ok{background:#E3F4EA;color:#1E6B3A} .err{background:#FDE7E7;color:#9B1C1C}
.hint{color:#7A7480;font-size:13px} .total{font-size:22px;font-weight:800}
"""


def _session(request: Request) -> str | None:
    token = request.cookies.get(COOKIE)
    return token if token in _tokens else None


def _page(title: str, body: str, session: str | None = None, message: str = '', error: str = '') -> HTMLResponse:
    count = sum(_shop_carts.get(session, {}).values()) if session else 0
    nav = (f'<a href="/mock-shop/products" data-testid="nav-products">Products</a>'
           f'<a href="/mock-shop/cart" data-testid="nav-cart">Cart ({count})</a>'
           f'<a href="/mock-shop/logout" data-testid="nav-logout">Logout</a>') if session else ''
    notice = (f'<div class="msg ok" role="status" data-testid="message">{html.escape(message)}</div>' if message else '') + \
             (f'<div class="msg err" role="alert" data-testid="error">{html.escape(error)}</div>' if error else '')
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(title)} · TestPilot Mock Shop</title>
<style>{STYLE}</style></head><body><header><b>🛒 TestPilot Mock Shop</b>{nav}</header>
<main>{notice}{body}</main></body></html>""")


def _redirect(path: str, message: str = '', error: str = '') -> RedirectResponse:
    query = f'?msg={quote(message)}' if message else f'?err={quote(error)}' if error else ''
    return RedirectResponse(path + query, status_code=303)


async def _form(request: Request) -> dict:
    data = parse_qs((await request.body()).decode('utf-8', 'ignore'))
    return {k: v[0].strip() for k, v in data.items()}


def _cart_lines(session: str) -> tuple:
    by_id = {p['id']: p for p in PRODUCTS}
    lines = []
    for pid, qty in _shop_carts.get(session, {}).items():
        product = by_id[pid]
        line_total = product['price']          # PLANTED BUG: should be product['price'] * qty
        lines.append({'id': pid, 'name': product['name'], 'price': product['price'], 'qty': qty, 'line_total': line_total})
    return lines, round(sum(line['line_total'] for line in lines), 2)


def _money(value: float) -> str:
    return f'₹{value:,.0f}' if float(value).is_integer() else f'₹{value:,.2f}'


@app.get('/mock-shop')
def shop_home(request: Request):
    return RedirectResponse('/mock-shop/products' if _session(request) else '/mock-shop/login', status_code=303)


@app.get('/mock-shop/login')
def shop_login_page(request: Request, msg: str = '', err: str = ''):
    return _page('Login', f"""
<div class="card" style="max-width:420px;margin:auto">
<h1>Login to your account</h1>
<form method="post" action="/mock-shop/login">
<label for="email">Email address</label><input id="email" name="email" type="email" data-testid="login-email" placeholder="you@example.com">
<label for="password">Password</label><input id="password" name="password" type="password" data-testid="login-password" placeholder="Password">
<button type="submit" data-testid="login-button">Login</button>
</form>
<p class="hint">Demo account: {DEMO_EMAIL} / {DEMO_PASSWORD}</p>
</div>""", message=msg, error=err)


@app.post('/mock-shop/login')
async def shop_login(request: Request):
    data = await _form(request)
    if data.get('email') != DEMO_EMAIL or data.get('password') != DEMO_PASSWORD:
        return _redirect('/mock-shop/login', error='Invalid email or password')
    token = secrets.token_hex(16)
    _tokens.add(token)
    response = _redirect('/mock-shop/products', message='Logged in as Demo Tester')
    response.set_cookie(COOKIE, token, httponly=True, samesite='lax')
    return response


@app.get('/mock-shop/logout')
def shop_logout(request: Request):
    session = _session(request)
    if session:
        _tokens.discard(session)
        _shop_carts.pop(session, None)
    response = _redirect('/mock-shop/login', message='You have been logged out')
    response.delete_cookie(COOKIE)
    return response


@app.get('/mock-shop/products')
def shop_products(request: Request, msg: str = '', err: str = ''):
    session = _session(request)
    if not session:
        return _redirect('/mock-shop/login', error='Please log in first')
    cards = ''.join(f"""
<div class="card" data-testid="product-{p['id']}">
<h3>{html.escape(p['name'])}</h3><div class="price">{_money(p['price'])}</div>
<form method="post" action="/mock-shop/cart/add">
<input type="hidden" name="product_id" value="{p['id']}">
<label for="qty-{p['id']}">Quantity</label><input class="qty" id="qty-{p['id']}" name="qty" type="number" min="1" value="1" data-testid="qty-{p['id']}">
<button type="submit" data-testid="add-{p['id']}">Add to cart</button>
</form></div>""" for p in PRODUCTS)
    return _page('Products', f'<h1>Products</h1><div class="products">{cards}</div>', session, msg, err)


@app.post('/mock-shop/cart/add')
async def shop_add(request: Request):
    session = _session(request)
    if not session:
        return _redirect('/mock-shop/login', error='Please log in first')
    data = await _form(request)
    pid = data.get('product_id', '')
    try:
        qty = int(data.get('qty') or 1)
    except ValueError:
        qty = 0
    if pid not in {p['id'] for p in PRODUCTS} or qty < 1:
        return _redirect('/mock-shop/products', error='Choose a product and a quantity of 1 or more')
    cart = _shop_carts.setdefault(session, {})
    cart[pid] = cart.get(pid, 0) + qty
    name = next(p['name'] for p in PRODUCTS if p['id'] == pid)
    return _redirect('/mock-shop/cart', message=f'{name} added to cart')


@app.get('/mock-shop/cart/clear')
def shop_clear(request: Request):
    session = _session(request)
    if session:
        _shop_carts.pop(session, None)
    return _redirect('/mock-shop/cart', message='Cart cleared')


@app.get('/mock-shop/cart')
def shop_cart(request: Request, msg: str = '', err: str = ''):
    session = _session(request)
    if not session:
        return _redirect('/mock-shop/login', error='Please log in first')
    lines, total = _cart_lines(session)
    if not lines:
        body = '<h1>Shopping Cart</h1><div class="card" data-testid="cart-empty">Your cart is empty. <a href="/mock-shop/products">Browse products</a></div>'
        return _page('Cart', body, session, msg, err)
    rows = ''.join(f"""<tr data-testid="cart-row-{l['id']}"><td>{html.escape(l['name'])}</td><td>{_money(l['price'])}</td>
<td data-testid="cart-qty-{l['id']}">{l['qty']}</td><td data-testid="cart-line-total-{l['id']}">{_money(l['line_total'])}</td></tr>""" for l in lines)
    body = f"""<h1>Shopping Cart</h1><div class="card"><table>
<tr><th>Product</th><th>Price</th><th>Quantity</th><th>Total</th></tr>{rows}</table>
<p class="total">Cart total: <span data-testid="cart-total">{_money(total)}</span></p>
<a href="/mock-shop/cart/clear" data-testid="clear-cart">Clear cart</a>
<form method="get" action="/mock-shop/checkout"><button type="submit" data-testid="proceed-checkout">Proceed to Checkout</button></form>
</div>"""
    return _page('Cart', body, session, msg, err)


@app.get('/mock-shop/checkout')
def shop_checkout(request: Request, msg: str = '', err: str = ''):
    session = _session(request)
    if not session:
        return _redirect('/mock-shop/login', error='Please log in first')
    lines, total = _cart_lines(session)
    if not lines:
        return _redirect('/mock-shop/cart', error='Your cart is empty')
    body = f"""<h1>Checkout</h1><div class="card"><h3>Delivery address</h3>
<form method="post" action="/mock-shop/checkout">
<label for="full_name">Full name</label><input id="full_name" name="full_name" data-testid="address-name">
<label for="address">Address</label><input id="address" name="address" data-testid="address-line">
<label for="city">City</label><input id="city" name="city" data-testid="address-city">
<label for="pincode">PIN code</label><input id="pincode" name="pincode" data-testid="address-pincode">
<p class="total">Amount to pay: {_money(total)}</p>
<button type="submit" data-testid="continue-payment">Continue to Payment</button></form></div>"""
    return _page('Checkout', body, session, msg, err)


@app.post('/mock-shop/checkout')
async def shop_checkout_submit(request: Request):
    session = _session(request)
    if not session:
        return _redirect('/mock-shop/login', error='Please log in first')
    data = await _form(request)
    missing = [label for key, label in (('full_name', 'Full name'), ('address', 'Address'), ('city', 'City'),
                                        ('pincode', 'PIN code')) if not data.get(key)]
    if missing:
        return _redirect('/mock-shop/checkout', error='Please fill in: ' + ', '.join(missing))
    if not re.fullmatch(r'\d{6}', data['pincode']):
        return _redirect('/mock-shop/checkout', error='PIN code must be 6 digits')
    _shop_address[session] = data
    return _redirect('/mock-shop/payment')


@app.get('/mock-shop/payment')
def shop_payment(request: Request, msg: str = '', err: str = ''):
    session = _session(request)
    if not session:
        return _redirect('/mock-shop/login', error='Please log in first')
    lines, total = _cart_lines(session)
    if not lines:
        return _redirect('/mock-shop/cart', error='Your cart is empty')
    if session not in _shop_address:
        return _redirect('/mock-shop/checkout', error='Please enter the delivery address first')
    body = f"""<h1>Payment</h1><div class="card" style="max-width:460px">
<p class="total">Amount: <span data-testid="pay-amount">{_money(total)}</span></p>
<form method="post" action="/mock-shop/payment">
<label for="card_holder">Name on card</label><input id="card_holder" name="card_holder" data-testid="card-holder">
<label for="card_number">Card number</label><input id="card_number" name="card_number" inputmode="numeric" data-testid="card-number" placeholder="1234 5678 9012 3456">
<label for="card_expiry">Expiry (MM/YY)</label><input id="card_expiry" name="card_expiry" data-testid="card-expiry" placeholder="MM/YY">
<label for="card_cvv">CVV</label><input id="card_cvv" name="card_cvv" type="password" data-testid="card-cvv" placeholder="123">
<button type="submit" data-testid="pay-button">Pay {_money(total)}</button></form>
<p class="hint">Test cards: {APPROVE_CARD} (success), {DECLINE_CARD} (declined). Any future expiry, any 3-digit CVV.</p>
</div>"""
    return _page('Payment', body, session, msg, err)


@app.post('/mock-shop/payment')
async def shop_pay(request: Request):
    session = _session(request)
    if not session:
        return _redirect('/mock-shop/login', error='Please log in first')
    lines, total = _cart_lines(session)
    if not lines:
        return _redirect('/mock-shop/cart', error='Your cart is empty')
    data = await _form(request)
    card = re.sub(r'\D', '', data.get('card_number', ''))
    if not data.get('card_holder') or not card:
        return _redirect('/mock-shop/payment', error='Name on card and card number are required')
    if not re.fullmatch(r'\d{3}', data.get('card_cvv', '')):
        return _redirect('/mock-shop/payment', error='Invalid CVV: must be 3 digits')
    match = re.fullmatch(r'(\d{2})/(\d{2})', data.get('card_expiry', ''))
    now = datetime.now()
    if not match or not 1 <= int(match.group(1)) <= 12 or (2000 + int(match.group(2)), int(match.group(1))) < (now.year, now.month):
        return _redirect('/mock-shop/payment', error='Invalid or expired card expiry (use MM/YY)')
    if card != APPROVE_CARD:
        reason = 'Card declined by issuer' if card == DECLINE_CARD else 'Unknown test card'
        return _redirect('/mock-shop/payment', error=f'Payment Declined: {reason}')
    order_id = f'ORD-{len(_orders) + 1001}'
    _orders[order_id] = {'order_id': order_id, 'amount': total, 'currency': 'INR', 'status': 'PAID',
                         'items': [{'name': l['name'], 'price': l['price'], 'qty': l['qty']} for l in lines],
                         'payment_id': f'PAY-{secrets.token_hex(4).upper()}', 'card_last4': card[-4:],
                         'created_at': datetime.now().isoformat(timespec='seconds')}
    _shop_carts.pop(session, None)
    return RedirectResponse(f'/mock-shop/order/{order_id}', status_code=303)


@app.get('/mock-shop/order/{order_id}')
def shop_order(order_id: str, request: Request):
    session = _session(request)
    order = _orders.get(order_id)
    if not session or not order:
        return _redirect('/mock-shop/login', error='Order not found')
    items = ''.join(f"<li>{html.escape(i['name'])} × {i['qty']}</li>" for i in order['items'])
    body = f"""<div class="card"><h1 data-testid="order-success">✅ Payment Successful</h1>
<p>Thank you! Your order has been placed.</p>
<p>Order ID: <b data-testid="order-id">{order_id}</b></p>
<p>Payment ID: <b data-testid="payment-id">{order['payment_id']}</b></p>
<p>Order status: <b data-testid="order-status">{order['status']}</b></p>
<p>Amount paid: <b data-testid="amount-paid">{_money(order['amount'])}</b> · Card ending {order['card_last4']}</p>
<ul>{items}</ul><a href="/mock-shop/products">Continue shopping</a></div>"""
    return _page('Order placed', body, session)
