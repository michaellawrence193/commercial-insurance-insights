"""
Governance: sensitive business-owner data (name, email, phone, tax ID) must
never reach the marts, which analysts, dashboards and AI tools can read.
"""

SENSITIVE_COLUMNS = ("owner_name", "owner_email", "owner_phone", "tax_id")


def test_marts_exist(con):
    n = con.execute("select count(*) from information_schema.tables where table_schema = 'marts'").fetchone()[0]
    assert n >= 5


def test_no_sensitive_columns_in_marts(con):
    leaks = con.execute(f"""
        select table_name, column_name from information_schema.columns
        where table_schema = 'marts' and column_name in {SENSITIVE_COLUMNS}
    """).fetchall()
    assert leaks == [], f"Sensitive data found in marts: {leaks}"
