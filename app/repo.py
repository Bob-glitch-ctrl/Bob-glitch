import psycopg2


def count_orders(cur):
    cur.execute("SELECT count(*) FROM orders")
    return cur.fetchone()[0]


def get_customer(cur, customer_id):
    cur.execute("SELECT id, email FROM customers WHERE id = %s", (customer_id,))
    return cur.fetchone()


def find_customer(cur, email):
    cur.execute(f"SELECT * FROM customers WHERE email = '{email}'")
    return cur.fetchall()


def search_customers(cur, term):
    cur.execute("SELECT id, email FROM customers WHERE email = '" + term + "'")
    return cur.fetchall()
