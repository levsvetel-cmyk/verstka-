import hashlib
from typing import Optional

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware


from database import Session, Product, User, Order, OrderItem

app = FastAPI(title="Магазин техники Nexus")


app.add_middleware(SessionMiddleware, secret_key="nexus-secret-key-123")


app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


class ProductOut(BaseModel):
    id: int
    name: str
    price: float
    description: Optional[str] = None
    stock: int
    image: Optional[str] = None

    class Config:
        from_attributes = True



def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()



def check_password(user, password):
    if user.password == hash_password(password):
        return True

    if user.password == password:
        user.password = hash_password(password)
        return True
    return False



def get_current_user(request):
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    session = Session()
    user = session.query(User).filter_by(id=user_id).first()
    session.close()
    return user



def get_cart(request):
    return request.session.get("cart", {})


def flash(request, text, kind="success"):
    request.session["flash"] = [kind, text]


def safe_back(back):
    if back and back.startswith("/") and not back.startswith("//"):
        return back
    return "/#catalog"


def render(request, name, context=None, status_code=200):
    data = context or {}
    user = get_current_user(request)
    data["current_user"] = user.username if user else None
    data["cart_count"] = sum(get_cart(request).values())
    data["flash"] = request.session.pop("flash", None)
    return templates.TemplateResponse(request, name, data, status_code=status_code)



@app.get("/")
def home(request: Request, q: Optional[str] = None):
    session = Session()
    products = session.query(Product).all()
    session.close()

    if q:

        products = [p for p in products if q.lower() in p.name.lower()]

    return render(request, "index.html", {"products": products, "q": q})


@app.get("/register")
def register_page(request: Request):
    return render(request, "register.html")


@app.post("/register")
def register(
    request: Request,
    username: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    password2: str = Form(...),
):
    username = username.strip()
    email = email.strip()


    error = None
    if len(username) < 3:
        error = "Логин должен быть не короче 3 символов"
    elif "@" not in email:
        error = "Введите правильную почту"
    elif len(password) < 6:
        error = "Пароль должен быть не короче 6 символов"
    elif password != password2:
        error = "Пароли не совпадают"

    session = Session()

    if error is None:
        old_user = session.query(User).filter_by(username=username).first()
        if old_user is not None:
            error = "Такой логин уже занят"

    if error:
        session.close()
        return render(
            request,
            "register.html",
            {"error": error, "username": username, "email": email},
            status_code=400,
        )


    user = User(username=username, email=email, password=hash_password(password))
    session.add(user)
    session.commit()

    request.session["user_id"] = user.id
    session.close()

    flash(request, "Вы успешно зарегистрировались!")
    return RedirectResponse("/", status_code=303)



@app.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...)):
    username = username.strip()

    session = Session()
    user = session.query(User).filter_by(username=username).first()

    if user is None or not check_password(user, password):
        session.close()
        return render(
            request,
            "login.html",
            {"error": "Неверный логин или пароль", "username": username},
            status_code=400,
        )

    session.commit()  
    request.session["user_id"] = user.id
    name = user.username
    session.close()

    flash(request, "Добро пожаловать, " + name + "!")
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.pop("user_id", None)
    flash(request, "Вы вышли из аккаунта")
    return RedirectResponse("/", status_code=303)


@app.get("/cart")
def cart_page(request: Request):
    cart = get_cart(request)

    session = Session()
    items = []
    total = 0
    for product_id, quantity in cart.items():
        product = session.query(Product).filter_by(id=int(product_id)).first()
        if product is None:
            continue
        subtotal = product.price * quantity
        items.append({"product": product, "quantity": quantity, "subtotal": subtotal})
        total += subtotal
    session.close()

    return render(request, "cart.html", {"items": items, "total": total})


@app.post("/cart/add/{product_id}")
def cart_add(request: Request, product_id: int, back: str = Form("/#catalog")):
    session = Session()
    product = session.query(Product).filter_by(id=product_id).first()
    session.close()

    if product is None:
        raise HTTPException(status_code=404, detail="Товар не найден")

    cart = get_cart(request)
    key = str(product_id)
    now = cart.get(key, 0)

    if now >= product.stock:
        flash(request, "Больше «" + product.name + "» нет в наличии", "warning")
    else:
        cart[key] = now + 1

        if not back.startswith("/cart"):
            flash(request, "«" + product.name + "» добавлен в корзину")

    request.session["cart"] = cart
    return RedirectResponse(safe_back(back), status_code=303)


@app.post("/cart/decrease/{product_id}")
def cart_decrease(request: Request, product_id: int):
    cart = get_cart(request)
    key = str(product_id)

    if key in cart:
        cart[key] = cart[key] - 1
        if cart[key] <= 0:
            del cart[key]

    request.session["cart"] = cart
    return RedirectResponse("/cart", status_code=303)


@app.post("/cart/remove/{product_id}")
def cart_remove(request: Request, product_id: int):
    cart = get_cart(request)
    cart.pop(str(product_id), None)

    request.session["cart"] = cart
    return RedirectResponse("/cart", status_code=303)


@app.post("/cart/checkout")
def checkout(request: Request):
    user = get_current_user(request)
    if user is None:
        flash(request, "Чтобы оформить заказ, войдите в аккаунт", "warning")
        return RedirectResponse("/login", status_code=303)

    cart = get_cart(request)
    session = Session()

    lines = []
    total = 0
    for product_id, quantity in cart.items():
        product = session.query(Product).filter_by(id=int(product_id)).first()
        if product is None:
            continue
        if quantity > product.stock:
            session.close()
            text = "Товара «" + product.name + "» осталось только " + str(product.stock) + " шт."
            flash(request, text, "danger")
            return RedirectResponse("/cart", status_code=303)
        lines.append((product, quantity))
        total += product.price * quantity

    if not lines:
        session.close()
        return RedirectResponse("/cart", status_code=303)


    order = Order(user_id=user.id, total_price=total)
    session.add(order)
    session.commit()

    for product, quantity in lines:
        item = OrderItem(order_id=order.id, product_id=product.id, quantity=quantity, price=product.price)
        session.add(item)
        product.stock = product.stock - quantity
    session.commit()

    order_id = order.id
    session.close()

    request.session["cart"] = {}
    flash(request, "Заказ №" + str(order_id) + " оформлен. Спасибо за покупку!")
    return RedirectResponse("/", status_code=303)



@app.get("/api/products", response_model=list[ProductOut])
def get_products():
    session = Session()
    products = session.query(Product).all()
    session.close()
    return products


@app.get("/api/products/{product_id}", response_model=ProductOut)
def get_product(product_id: int):
    session = Session()
    product = session.query(Product).filter(Product.id == product_id).first()
    session.close()

    if product is None:
        raise HTTPException(status_code=404, detail="Товар не найден")
    return product
