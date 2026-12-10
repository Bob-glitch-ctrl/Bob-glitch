import psycopg2


def count_orders(cur):
    cur.execute("SELECT count(*) FROM orders")
    return cur.fetchone()[0]


def get_customer(cur, customer_id):
    cur.execute("SELECT id, email FROM customers WHERE id = %s", (customer_id,))
    return cur.fetchone()


def orders_by_status(cur, status):
    cur.execute("SELECT id, total FROM orders WHERE status = %s ORDER BY total", (status,))
    return cur.fetchall()
