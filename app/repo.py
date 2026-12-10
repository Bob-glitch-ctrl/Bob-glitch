import psycopg2


def count_orders(cur):
    cur.execute("SELECT count(*) FROM orders")
    return cur.fetchone()[0]


def get_customer(cur, customer_id):
    cur.execute("SELECT id, email FROM customers WHERE id = %s", (customer_id,))
    return cur.fetchone()


def totals(cur, customer_ids):
    result = {}
    for cid in customer_ids:
        cur.execute("SELECT sum(total) FROM orders WHERE customer_id = %s", (cid,))
        result[cid] = cur.fetchone()[0]
    return result
