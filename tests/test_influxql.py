import pytest

from influxdbmcp.influxql import (
    InfluxQLValidationError,
    MeasurementPolicy,
    quote_ident,
    quote_regex,
    quote_string,
    tokenize,
    validate_query,
)

DB = "stats4lox"


@pytest.mark.parametrize(
    "q",
    [
        'SELECT mean("Default") FROM "Wohnzimmer Temperatur" WHERE time > now() - 7d GROUP BY time(1h) fill(none)',
        "SELECT * FROM cpu LIMIT 10;",
        'SELECT "value" / 2 FROM m',
        "SELECT a/b FROM m",
        "SELECT (a + b) / 2 FROM m",
        "SELECT /temp/ FROM m",
        'SELECT * FROM /^Wohn/ WHERE "room" =~ /Bad|K\\/che/',
        "SELECT * FROM \"stats4lox\".\"autogen\".\"m\"",
        "SELECT * FROM stats4lox..m",
        "SELECT * FROM autogen.m",
        "SELECT mean(x) FROM (SELECT x FROM m WHERE time > now() - 1d) GROUP BY time(1h)",
        "SELECT * FROM m WHERE \"name\" = 'DROP; DELETE INTO'",
        'SELECT "drop", "into" FROM "insert"',
        "SHOW MEASUREMENTS",
        "SHOW MEASUREMENTS ON stats4lox WITH MEASUREMENT =~ /Temp/",
        'SHOW FIELD KEYS FROM "m"',
        "SHOW TAG KEYS",
        'SHOW TAG VALUES FROM "m" WITH KEY = "room"',
        "SHOW SERIES CARDINALITY",
        "SHOW SERIES EXACT CARDINALITY FROM m",
        "SHOW RETENTION POLICIES ON stats4lox",
        "select count(*) from m where time >= '2026-01-01T00:00:00Z'",
        "SELECT INTEGRAL(x, 1h), ELAPSED(x, 1s), PERCENTILE(x, 95) FROM m",
        "SELECT x::float FROM m",
    ],
)
def test_accepts_read_only(q):
    validate_query(q, DB)


@pytest.mark.parametrize(
    "q,reason",
    [
        ("SELECT * INTO other FROM m", "INTO"),
        ('SELECT * INTO "stats4lox"."autogen"."x" FROM m', "INTO"),
        ("select mean(x) into y from m group by time(1h)", "INTO"),
        ("DROP DATABASE stats4lox", "DROP"),
        ("DROP MEASUREMENT m", "DROP"),
        ("DELETE FROM m", "DELETE"),
        ("INSERT m value=1", "INSERT"),
        ("CREATE DATABASE x", "CREATE"),
        ("ALTER RETENTION POLICY autogen ON stats4lox DURATION 1d", "ALTER"),
        ("GRANT ALL ON stats4lox TO u", "GRANT"),
        ("REVOKE READ ON stats4lox FROM u", "REVOKE"),
        ("KILL QUERY 1", "KILL"),
        ("SET PASSWORD FOR u = 'x'", "SET"),
        ("SHOW USERS", "USERS"),
        ("SHOW GRANTS FOR u", "GRANTS"),
        ("SHOW DATABASES", "DATABASES"),
        ("SHOW QUERIES", "QUERIES"),
        ("SHOW STATS", "STATS"),
        ("SHOW DIAGNOSTICS", "DIAGNOSTICS"),
        ("SHOW SHARDS", "SHARDS"),
        ("SHOW CONTINUOUS QUERIES", "CONTINUOUS"),
        ("SHOW SUBSCRIPTIONS", "SUBSCRIPTIONS"),
        ("EXPLAIN ANALYZE SELECT * FROM m", "EXPLAIN"),
        ("SELECT * FROM m; DROP DATABASE x", ""),
        ("SELECT * FROM m; SELECT * FROM n", "Multiple statements"),
        ("SELECT * FROM m;;", "Multiple statements"),
        ("SELECT * FROM m -- comment", "Comments"),
        ("SELECT * FROM m /* x */", "Comments"),
        ("SELECT * FROM otherdb.autogen.m", "database"),
        ('SELECT * FROM "otherdb".."m"', "database"),
        ("SELECT * FROM (SELECT * FROM otherdb.autogen.m)", "database"),
        ("SHOW MEASUREMENTS ON otherdb", "database"),
        ("SHOW TAG KEYS ON _internal", "database"),
        ("", "Empty"),
        ("   ;", "Empty"),
        ("SELECT * FROM m WHERE x = 'unterminated", "Unterminated"),
        ("SELECT * FROM m\x00", "Control"),
        ("UPDATE m SET x=1", "SET"),
        ("FOO BAR", "Only SELECT"),
        ("SHOW MEASUREMENTS; SHOW USERS", ""),
        ("SELECT * FROM m WHERE (SHOW)", "SHOW"),
    ],
)
def test_rejects(q, reason):
    with pytest.raises(InfluxQLValidationError) as exc:
        validate_query(q, DB)
    assert reason.lower() in str(exc.value).lower()


def test_rejects_too_long():
    with pytest.raises(InfluxQLValidationError):
        validate_query("SELECT " + "a," * 5000 + "b FROM m", DB)


def test_semicolon_inside_literals_is_single_statement():
    vq = validate_query("SELECT * FROM \"a;b\" WHERE t = 'x;y' AND r =~ /c;d/", DB)
    assert vq.measurements == ["a;b"]


def test_measurement_policy():
    policy = MeasurementPolicy(allow=["Wohn.*", "Bad"], deny=["Wohnzimmer Geheim"])
    validate_query('SELECT * FROM "Wohnzimmer Temperatur"', DB, policy)
    with pytest.raises(InfluxQLValidationError, match="not allowed"):
        validate_query('SELECT * FROM "Wohnzimmer Geheim"', DB, policy)
    with pytest.raises(InfluxQLValidationError, match="not allowed"):
        validate_query('SELECT * FROM "Kueche"', DB, policy)
    with pytest.raises(InfluxQLValidationError, match="Regular expressions"):
        validate_query("SELECT * FROM /.*/", DB, policy)
    with pytest.raises(InfluxQLValidationError, match="not allowed"):
        validate_query('SELECT * FROM "Wohnzimmer Temperatur", "Kueche"', DB, policy)
    with pytest.raises(InfluxQLValidationError, match="not allowed"):
        validate_query('SELECT * FROM (SELECT * FROM "Kueche")', DB, policy)
    # SHOW with regex is allowed (results are filtered afterwards)
    validate_query("SHOW MEASUREMENTS WITH MEASUREMENT =~ /x/", DB, policy)


@pytest.mark.parametrize("name", ["simple", 'Weird "Name", with=chars', "back\\slash", "Ümlaut Bad", "a'b"])
def test_quote_ident_roundtrip(name):
    toks = tokenize(quote_ident(name))
    assert len(toks) == 1 and toks[0].value == name


@pytest.mark.parametrize("value", ["x", "it's", "a\\b", "'; DROP DATABASE x; --"])
def test_quote_string_roundtrip(value):
    q = f"SELECT * FROM m WHERE t = {quote_string(value)}"
    vq = validate_query(q, DB)
    assert vq.statement == "SELECT"
    toks = tokenize(quote_string(value))
    assert len(toks) == 1 and toks[0].value == value


def test_quote_rejects_control_chars():
    with pytest.raises(InfluxQLValidationError):
        quote_ident("a\nb")
    with pytest.raises(InfluxQLValidationError):
        quote_string("a\rb")
    with pytest.raises(InfluxQLValidationError):
        quote_ident("")


def test_quote_regex():
    assert quote_regex("a/b") == "/a\\/b/"
    with pytest.raises(InfluxQLValidationError):
        quote_regex("(")
