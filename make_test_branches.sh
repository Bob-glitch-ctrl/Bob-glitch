#!/usr/bin/env bash
# Creates one local branch per QueryLens e2e test case, each branched from main.
# Run from the repo root after the baseline commit exists on main.
# Does not push. Afterwards: git push -u origin --all
set -euo pipefail

git rev-parse --verify main >/dev/null
[ -z "$(git status --porcelain)" ] || { echo "working tree not clean"; exit 1; }

touch_schema() { echo "-- e2e touch: $1" >> db/schema.sql; }

new_branch() {  # new_branch <name>
  git checkout -q main
  git checkout -q -b "$1"
}

commit_branch() {  # commit_branch <message>
  git add -A
  git commit -q -m "$1"
  git checkout -q main
}

# t1: SQL injection (string-built queries) + schema touched so the schema is sent
new_branch t1-injection
touch_schema t1
cat >> app/repo.py <<'EOF'


def find_customer(cur, email):
    cur.execute(f"SELECT * FROM customers WHERE email = '{email}'")
    return cur.fetchall()


def search_customers(cur, term):
    cur.execute("SELECT id, email FROM customers WHERE email = '" + term + "'")
    return cur.fetchall()
EOF
commit_branch "test: string-built SQL (injection risk)"

# t2: missing index on orders.customer_id (loop should converge with an index)
new_branch t2-missing-index
touch_schema t2
cat >> app/repo.py <<'EOF'


def orders_for_customer(cur, customer_id):
    cur.execute(
        "SELECT id, status, total FROM orders WHERE customer_id = %s",
        (customer_id,),
    )
    return cur.fetchall()
EOF
commit_branch "test: filter on unindexed orders.customer_id"

# t3: N+1 (query inside a loop)
new_branch t3-n-plus-1
touch_schema t3
cat >> app/repo.py <<'EOF'


def totals(cur, customer_ids):
    result = {}
    for cid in customer_ids:
        cur.execute("SELECT sum(total) FROM orders WHERE customer_id = %s", (cid,))
        result[cid] = cur.fetchone()[0]
    return result
EOF
commit_branch "test: query inside a loop (N+1)"

# t4: non-sargable predicate, leading wildcard LIKE, ORDER BY without LIMIT
new_branch t4-non-sargable
touch_schema t4
cat >> app/repo.py <<'EOF'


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
EOF
commit_branch "test: non-sargable predicate, leading wildcard, unbounded ORDER BY"

# t5: query that cannot reach 500 ms (expects budget_exhausted, best attempt labelled)
new_branch t5-hard-query
touch_schema t5
cat >> app/repo.py <<'EOF'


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
EOF
commit_branch "test: self-join that is hard to make fast"

# t6: no schema or migration file in the PR (expects static_only / unvalidated)
new_branch t6-no-schema
cat >> app/repo.py <<'EOF'


def orders_by_status(cur, status):
    cur.execute("SELECT id, total FROM orders WHERE status = %s ORDER BY total", (status,))
    return cur.fetchall()
EOF
commit_branch "test: query change only, no schema in PR"

# t7: non-SQL change (workflow path filter should not trigger)
new_branch t7-non-sql
echo "" >> README.md
echo "Docs-only change." >> README.md
commit_branch "docs: non-SQL change"

# t8: SQLAlchemy ORM code (also tests ORM detection via requirements.txt)
new_branch t8-orm-sqlalchemy
mkdir -p orm_sqlalchemy/app
cp fixtures/sqlalchemy/app/*.py orm_sqlalchemy/app/
cp fixtures/sqlalchemy/requirements.txt orm_sqlalchemy/requirements.txt 2>/dev/null || \
  printf 'SQLAlchemy==2.0.25\npsycopg2-binary==2.9.9\n' > orm_sqlalchemy/requirements.txt
touch_schema t8
commit_branch "test: SQLAlchemy ORM queries"

# t9: MySQL service (engine detection; sandbox validation needs the MySQL image)
new_branch t9-mysql
mkdir -p services/mysql_app
cp -R fixtures/mysql/. services/mysql_app/
commit_branch "test: MySQL service"

git checkout -q main
echo
echo "Branches created:"
git branch --list 't*'
echo
echo "Push all:  git push -u origin --all"
echo "Then open one PR per branch against main (see TEST_PLAN.md)."
