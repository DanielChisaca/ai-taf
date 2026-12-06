"""API de demostración para probar AI-TAF de principio a fin sin Docker ni JVM.

Tiene lógica con ramas (validaciones, descuentos, clasificación) y un fallo deliberado que
provoca un 500, para comprobar que el pipeline detecta fallos y mide cobertura.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

app = FastAPI(title="Demo Shop API", version="1.0.0")


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    price: float = Field(gt=0)
    stock: int = Field(ge=0, default=0)
    category: str = "general"


class Product(ProductIn):
    id: int


class OrderIn(BaseModel):
    productId: int
    quantity: int = Field(gt=0)
    coupon: str | None = None


class Order(BaseModel):
    id: int
    productId: int
    quantity: int
    total: float
    discount: float


_products: dict[int, Product] = {}
_orders: dict[int, Order] = {}
_seq = {"product": 0, "order": 0}


@app.post("/products", response_model=Product, status_code=201, responses={409: {"description": "Duplicado"}})
def create_product(p: ProductIn) -> Product:
    if any(x.name.lower() == p.name.lower() for x in _products.values()):
        raise HTTPException(409, "product name already exists")
    _seq["product"] += 1
    prod = Product(id=_seq["product"], **p.model_dump())
    _products[prod.id] = prod
    return prod


@app.get("/products", response_model=list[Product], responses={400: {"description": "Rango inválido"}})
def list_products(min_price: float | None = None, max_price: float | None = None,
                  category: str | None = None, in_stock: bool = False) -> list[Product]:
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(400, "min_price must be <= max_price")
    out = list(_products.values())
    if min_price is not None:
        out = [p for p in out if p.price >= min_price]
    if max_price is not None:
        out = [p for p in out if p.price <= max_price]
    if category:
        out = [p for p in out if p.category == category]
    if in_stock:
        out = [p for p in out if p.stock > 0]
    return out


@app.get("/products/{product_id}", response_model=Product, responses={404: {"description": "No existe"}})
def get_product(product_id: int) -> Product:
    if product_id not in _products:
        raise HTTPException(404, "product not found")
    return _products[product_id]


@app.put("/products/{product_id}", response_model=Product, responses={404: {"description": "No existe"}})
def update_product(product_id: int, p: ProductIn) -> Product:
    if product_id not in _products:
        raise HTTPException(404, "product not found")
    prod = Product(id=product_id, **p.model_dump())
    _products[product_id] = prod
    return prod


@app.delete("/products/{product_id}", status_code=204, responses={404: {"description": "No existe"}, 409: {"description": "Con pedidos"}})
def delete_product(product_id: int) -> None:
    if product_id not in _products:
        raise HTTPException(404, "product not found")
    if any(o.productId == product_id for o in _orders.values()):
        raise HTTPException(409, "product has orders")
    del _products[product_id]


@app.post("/orders", response_model=Order, status_code=201,
          responses={404: {"description": "Producto inexistente"}, 409: {"description": "Sin stock"}, 400: {"description": "Cupón inválido"}})
def create_order(o: OrderIn) -> Order:
    prod = _products.get(o.productId)
    if prod is None:
        raise HTTPException(404, "product not found")
    if o.quantity > prod.stock:
        raise HTTPException(409, "insufficient stock")
    discount = 0.0
    if o.quantity >= 10:
        discount += 0.05  # descuento por volumen
    if o.coupon:
        if o.coupon == "WELCOME10":
            discount += 0.10
        elif o.coupon.startswith("VIP-") and len(o.coupon) == 8:
            discount += 0.20
        else:
            raise HTTPException(400, "invalid coupon")
    if prod.category == "clearance":
        # Fallo deliberado: el descuento de liquidación divide por (stock - cantidad), que puede ser 0.
        discount += 1 / (prod.stock - o.quantity) * 0.1
    total = round(prod.price * o.quantity * (1 - min(discount, 0.5)), 2)
    prod.stock -= o.quantity
    _seq["order"] += 1
    order = Order(id=_seq["order"], productId=o.productId, quantity=o.quantity, total=total, discount=round(discount, 4))
    _orders[order.id] = order
    return order


@app.get("/orders/{order_id}", response_model=Order, responses={404: {"description": "No existe"}})
def get_order(order_id: int) -> Order:
    if order_id not in _orders:
        raise HTTPException(404, "order not found")
    return _orders[order_id]


@app.get("/triangle", responses={400: {"description": "Lados inválidos"}})
def classify_triangle(a: int = Query(...), b: int = Query(...), c: int = Query(...)) -> dict:
    if min(a, b, c) <= 0:
        raise HTTPException(400, "sides must be positive")
    x, y, z = sorted((a, b, c))
    if x + y <= z:
        return {"type": "invalid"}
    if a == b == c:
        return {"type": "equilateral"}
    if a == b or b == c or a == c:
        return {"type": "isosceles"}
    if x * x + y * y == z * z:
        return {"type": "right-scalene"}
    return {"type": "scalene"}


def reset_state() -> None:
    _products.clear()
    _orders.clear()
    _seq.update(product=0, order=0)
