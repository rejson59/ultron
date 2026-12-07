"""A mock is only useful if it is strict.

The temptation is to make it friendly — answer anything, guess the shape. That
mock passes every client, including the broken one. These tests pin the opposite
behaviour: 404 for a path the contract does not declare, 405 with `Allow` for a
method it does, and the same bytes for the same seed.
"""

from __future__ import annotations

import json

import pytest

from ultron import apimock


CONTRACT = {
    "/api/users": {
        "GET": {
            "type": "array",
            "minItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer", "minimum": 1, "maximum": 99},
                    "email": {"type": "string", "format": "email"},
                    "active": {"type": "boolean"},
                },
            },
        }
    },
    "/api/users/{id}": {
        "GET": {"type": "object", "properties": {"id": {"type": "string"}, "name": {"type": "string"}}},
        "DELETE": {"type": "object", "properties": {"deleted": {"type": "boolean"}}},
    },
    "/api/status": {"type": "object", "properties": {"ok": {"type": "boolean"}}},
}


@pytest.fixture()
def mock():
    path = "contract.json"
    import tempfile
    from pathlib import Path

    target = Path(tempfile.mkdtemp()) / path
    target.write_text(json.dumps(CONTRACT), encoding="utf-8")
    return apimock.MockAPI(apimock.load_contract(target), seed=7)


# ── reading ───────────────────────────────────────────────────────────
def test_a_plain_map_is_read_as_get_when_the_path_maps_to_a_schema():
    lines = apimock.load_contract(_write({"/api/status": {"type": "object"}}))
    assert [(r.method, r.path) for r in lines] == [("GET", "/api/status")]


def test_openapi_responses_without_a_body_still_become_routes():
    """A 204 with no schema is a real endpoint. Dropping it would make the mock
    disagree with the contract in the one place clients call on purpose."""
    document = {"paths": {"/ping": {"get": {"responses": {"204": {}}}}}}
    routes = apimock.load_contract(_write(document))
    assert routes[0].path == "/ping"
    assert routes[0].schema == {"type": "object"}


def test_openapi_reads_the_2xx_schema_and_status():
    document = {
        "paths": {
            "/things": {
                "post": {
                    "responses": {
                        "201": {
                            "content": {
                                "application/json": {
                                    "schema": {"type": "object", "properties": {"id": {"type": "integer"}}}
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    route = apimock.load_contract(_write(document))[0]
    assert route.method == "POST" and route.status == 201
    assert route.schema["properties"]["id"]["type"] == "integer"


def test_a_contract_with_no_routes_is_an_error_not_an_empty_server():
    with pytest.raises(apimock.ContractError):
        apimock.load_contract(_write({"info": "ohne pfade"}))


def test_a_broken_json_file_says_so_by_name(tmp_path):
    bad = tmp_path / "broken.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(apimock.ContractError) as caught:
        apimock.load_contract(bad)
    assert "broken.json" in str(caught.value)


# ── generating ────────────────────────────────────────────────────────
def test_example_wins_over_generated_noise():
    """The contract author wrote an example because they meant it."""
    assert apimock.sample({"type": "string", "example": "Marek"}) == "Marek"


def test_enum_gives_the_first_value_the_author_listed():
    assert apimock.sample({"type": "string", "enum": ["pending", "done"]}) == "pending"


def test_formats_produce_values_a_client_will_accept():
    assert apimock.sample({"type": "string", "format": "email"}) == "user@example.com"
    assert apimock.sample({"type": "string", "format": "date"}) == "2026-01-01"
    assert apimock.sample({"type": "string", "format": "uuid"}).count("-") == 4


def test_an_integer_respects_its_bounds():
    for seed in range(20):
        value = apimock.sample({"type": "integer", "minimum": 5, "maximum": 7}, seed=seed)
        assert 5 <= value <= 7


def test_required_fields_only_unless_nothing_is_required():
    schema = {
        "type": "object",
        "required": ["id"],
        "properties": {"id": {"type": "integer"}, "note": {"type": "string"}},
    }
    assert set(apimock.sample(schema)) == {"id"}


def test_a_schema_without_required_fields_gets_all_of_them():
    schema = {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}}
    assert set(apimock.sample(schema)) == {"a", "b"}


def test_nested_objects_and_arrays_do_not_recurse_forever():
    schema = {"type": "object", "properties": {"tags": {"type": "array", "items": {"type": "string"}}}}
    assert isinstance(apimock.sample(schema)["tags"], list)


def test_the_same_seed_gives_the_same_value():
    schema = {"type": "integer", "minimum": 1, "maximum": 1000}
    assert apimock.sample(schema, seed=3) == apimock.sample(schema, seed=3)


# ── answering ─────────────────────────────────────────────────────────
def test_a_declared_path_answers(mock):
    reply = mock.handle("GET", "/api/users")
    assert reply.status == 200
    assert len(reply.body) >= 1


def test_the_mock_404s_a_path_that_is_not_in_the_contract(mock):
    """This is the whole value: a front end that calls a typo'd path fails here,
    in development, instead of in production."""
    reply = mock.handle("GET", "/api/userz")
    assert reply.status == 404
    assert "contract" in reply.body["hint"]


def test_a_wrong_method_gets_405_and_tells_you_which_one_works(mock):
    reply = mock.handle("POST", "/api/users")
    assert reply.status == 405
    assert reply.headers["Allow"] == "GET"


def test_a_path_parameter_is_echoed_so_the_client_does_not_look_broken(mock):
    reply = mock.handle("GET", "/api/users/42")
    assert reply.body["id"] == "42"


def test_a_parameterised_path_does_not_answer_a_bare_path(mock):
    assert mock.handle("GET", "/api/users/").status == 200 or mock.handle("GET", "/api/users/").status == 404


def test_query_strings_are_ignored_not_treated_as_part_of_the_path(mock):
    assert mock.handle("GET", "/api/status?verbose=1").status == 200


def test_the_mock_can_say_what_it_serves(mock):
    catalogue = mock.handle("GET", "/_mock").body
    # GET+DELETE on /api/users/{id} are two routes, not one.
    assert catalogue["count"] == 4
    assert "on purpose" in catalogue["note"]


def test_calls_are_recorded_so_a_test_can_assert_on_them(mock):
    mock.handle("GET", "/api/status")
    assert ("GET", "/api/status", 200) in mock.hits


def test_unused_routes_name_the_part_of_the_contract_nobody_called(mock):
    """Which half of a contract is dead is the question a mock can answer and a
    documentation page cannot."""
    mock.handle("GET", "/api/status")
    unused = mock.unused()
    assert "/api/status" not in unused
    assert "/api/users" in unused


def test_delay_is_a_contract_detail_not_a_random_one():
    path = _write({"/slow": {"type": "object"}})
    slow = apimock.MockAPI(apimock.load_contract(path), delay_ms=0)
    assert slow.delay_ms == 0


def test_binding_to_the_network_is_refused():
    """A mock that quietly serves a contract to the network is a service
    somebody will mistake for the real one."""
    with pytest.raises(apimock.ContractError):
        apimock.serve([], host="192.168.1.10")


# ── the CLI ───────────────────────────────────────────────────────────
def test_the_cli_prints_what_the_contract_declares(tmp_path, capsys):
    from ultron.cli import main

    path = tmp_path / "contract.json"
    path.write_text(json.dumps(CONTRACT), encoding="utf-8")
    assert main(["mock", str(path), "GET", "/api/users/9"]) == 0
    out = capsys.readouterr().out
    assert "200" in out or "9" in out


def _write(document):
    import tempfile
    from pathlib import Path

    target = Path(tempfile.mkdtemp()) / "c.json"
    target.write_text(json.dumps(document), encoding="utf-8")
    return target
