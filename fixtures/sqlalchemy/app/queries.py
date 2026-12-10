from sqlalchemy import select, text
from sqlalchemy.orm import Session
from app.models import Customer, Order


def paid_orders(session: Session):
    return session.query(Order).filter(Order.status == "paid").order_by(Order.total).all()


def customers_stmt():
    return select(Customer).where(Customer.email.like("%@example.com"))


def orders_of(session: Session, ids):
    out = []
    for cid in ids:
        out.append(session.query(Order).filter(Order.customer_id == cid).all())
    return out


def raw(session: Session, name):
    return session.execute(text("SELECT id FROM customers WHERE email = :e"), {"e": name})
