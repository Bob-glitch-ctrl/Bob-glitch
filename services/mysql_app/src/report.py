import pymysql

SQL = """
SELECT u.name, COUNT(*) AS n
FROM users u, events e
WHERE e.user_id = u.id
GROUP BY u.name
"""


def run(conn):
    with conn.cursor() as cur:
        cur.execute(SQL)
        return cur.fetchall()
