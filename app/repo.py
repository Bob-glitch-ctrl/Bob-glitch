import psycopg2


def count_orders(cur):
    cur.execute("SELECT count(*) FROM orders")
    return cur.fetchone()[0]


def get_customer(cur, customer_id):
    cur.execute("SELECT id, email FROM customers WHERE id = %s", (customer_id,))
    return cur.fetchone()


def same_total_pairs(cur):
    cur.execute(
        """
        SELECT a.customer_id, count(*)
        FROM orders a
        JOIN orders b ON a.total = b.total AND a.id <> b.id
        GROUP BY a.customer_id
        """
    )
    return cur.fetchall()
