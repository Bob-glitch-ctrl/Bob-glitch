import psycopg2


def count_orders(cur):
    cur.execute("SELECT count(*) FROM orders")
    return cur.fetchone()[0]


def get_customer(cur, customer_id):
    cur.execute("SELECT id, email FROM customers WHERE id = %s", (customer_id,))
    return cur.fetchone()


def find_by_lower_email(cur, email):
    cur.execute("SELECT id FROM customers WHERE lower(email) = %s", (email,))
    return cur.fetchall()


def search_suffix(cur, suffix):
    cur.execute("SELECT id, email FROM customers WHERE email LIKE %s", ("%" + suffix,))
    return cur.fetchall()


def recent_orders(cur, status):
    cur.execute(
        "SELECT id, total, created_at FROM orders WHERE status = %s ORDER BY created_at DESC",
        (status,),
    )
    return cur.fetchall()
