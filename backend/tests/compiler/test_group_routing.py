"""Settings-group routes: per-client defaults, fail-closed, route-check parity."""

from __future__ import annotations

import pytest
from helpers import entry_input, routing_spec, site_rule, vless_exit

from app.compiler import (
    CompileError,
    GroupRouteSpec,
    compile_entry_config,
    match_route,
    validate_routing,
)

BASE_DIR = "/srv/vpn/node"
PRIVATE_RULE = {
    "type": "field",
    "ip": ["geoip:private", "169.254.169.254/32"],
    "outboundTag": "block",
}
RU_DOMAIN_RULE = {
    "type": "field",
    "domain": ["geosite:category-ru"],
    "outboundTag": "direct",
}
RU_IP_RULE = {"type": "field", "ip": ["geoip:ru"], "outboundTag": "direct"}
DEFAULT_RULE = {"type": "field", "network": "tcp,udp", "balancerTag": "bal-default"}
CATCH_ALL_BLOCK = {"type": "field", "network": "tcp,udp", "outboundTag": "block"}


def _routing(**overrides):  # noqa: ANN001, ANN202 - test helper
    values = {
        "exits": (
            vless_exit(1, "nl-1", "203.0.113.10", region="NL"),
            vless_exit(2, "us-1", "203.0.113.11", region="US"),
            vless_exit(3, "de-1", "203.0.113.12", region="DE"),
        ),
        "default_exit_ids": (1,),
        "group_routes": (
            GroupRouteSpec(
                id=10,
                name="Клиент Дмитрий",
                emails=("client-1@vpn",),
                exit_ids=(2,),
            ),
        ),
    }
    values.update(overrides)
    return routing_spec(**values)


def _compile(routing):  # noqa: ANN001, ANN202 - test helper
    return compile_entry_config(entry_input(routing, base_dir=BASE_DIR))


def test_group_rule_sits_after_ru_and_before_default() -> None:
    config = _compile(_routing())
    rules = config["routing"]["rules"]
    assert rules[0] == PRIVATE_RULE
    assert rules[1] == RU_DOMAIN_RULE
    assert rules[2] == RU_IP_RULE
    assert rules[3] == {"type": "field", "user": ["client-1@vpn"], "balancerTag": "bal-group-10"}
    assert rules[4] == DEFAULT_RULE
    assert rules[5] == CATCH_ALL_BLOCK


def test_group_outbounds_and_balancer_are_scoped() -> None:
    config = _compile(_routing())
    tags = [outbound["tag"] for outbound in config["outbounds"]]
    assert "group-10-us-1" in tags
    assert "group-10-nl-1" not in tags
    assert "group-10-de-1" not in tags
    balancer = next(item for item in config["routing"]["balancers"] if item["tag"] == "bal-group-10")
    assert balancer == {
        "tag": "bal-group-10",
        "selector": ["group-10-"],
        "strategy": {"type": "leastPing"},
        "fallbackTag": "block",
    }


def test_group_without_usable_exit_blocks_fail_closed() -> None:
    routing = _routing(
        exits=(
            vless_exit(1, "nl-1", "203.0.113.10"),
            vless_exit(2, "us-1", "203.0.113.11", enabled=False),
        ),
        group_routes=(
            GroupRouteSpec(id=10, name="off", emails=("client-1@vpn",), exit_ids=(2,)),
        ),
    )
    config = _compile(routing)
    rule = config["routing"]["rules"][3]
    assert rule == {"type": "field", "user": ["client-1@vpn"], "outboundTag": "block"}
    assert not any(item["tag"] == "bal-group-10" for item in config["routing"]["balancers"])


def test_disabled_group_is_not_compiled() -> None:
    routing = _routing(
        group_routes=(
            GroupRouteSpec(
                id=10, name="off", emails=("client-1@vpn",), exit_ids=(2,), enabled=False
            ),
        )
    )
    config = _compile(routing)
    assert not any(rule.get("user") for rule in config["routing"]["rules"])
    assert not any(item["tag"] == "bal-group-10" for item in config["routing"]["balancers"])


def test_empty_group_has_no_rule() -> None:
    routing = _routing(
        group_routes=(GroupRouteSpec(id=10, name="empty", emails=(), exit_ids=(2,)),)
    )
    config = _compile(routing)
    assert not any(rule.get("user") for rule in config["routing"]["rules"])


def test_duplicate_client_email_across_groups_is_refused() -> None:
    routing = _routing(
        group_routes=(
            GroupRouteSpec(id=10, name="a", emails=("client-1@vpn",), exit_ids=(2,)),
            GroupRouteSpec(id=11, name="b", emails=("client-1@vpn",), exit_ids=(3,)),
        )
    )
    with pytest.raises(CompileError):
        _compile(routing)


def test_validation_reports_unknown_exit_and_client_conflict() -> None:
    routing = _routing(
        group_routes=(
            GroupRouteSpec(id=10, name="a", emails=("client-1@vpn",), exit_ids=(99,)),
            GroupRouteSpec(id=11, name="b", emails=("client-1@vpn",), exit_ids=(2,)),
        )
    )
    codes = [issue.code for issue in validate_routing(routing)]
    assert "group_unknown_exit" in codes
    assert "group_client_conflict" in codes


def test_match_route_uses_group_for_member_and_default_for_others() -> None:
    routing = _routing()
    member = match_route("example.com", routing, user="client-1@vpn")
    assert member.kind == "group"
    assert member.exit_ids == (2,)
    assert member.compiled_rule == {
        "type": "field",
        "user": ["client-1@vpn"],
        "balancerTag": "bal-group-10",
    }

    other = match_route("example.com", routing, user="client-2@vpn")
    assert other.kind == "default"
    assert other.exit_ids == (1,)


def test_match_route_keeps_site_rule_above_group() -> None:
    routing = _routing(site_rules=(site_rule(5, values=("anthropic.com",), allowed_exit_ids=(1,)),))
    member = match_route("anthropic.com", routing, user="client-1@vpn")
    assert member.kind == "site_rule"
    assert member.exit_ids == (1,)


def test_match_route_group_without_exit_blocks_member() -> None:
    routing = _routing(
        exits=(
            vless_exit(1, "nl-1", "203.0.113.10"),
            vless_exit(2, "us-1", "203.0.113.11", enabled=False),
        ),
        group_routes=(
            GroupRouteSpec(id=10, name="off", emails=("client-1@vpn",), exit_ids=(2,)),
        ),
    )
    member = match_route("example.com", routing, user="client-1@vpn")
    assert member.kind == "block"
    assert "fail-closed" in member.explanation


def test_group_site_rule_compiles_with_user_and_own_balancer() -> None:
    routing = _routing(
        group_routes=(
            GroupRouteSpec(id=10, name="Клиент Дмитрий", emails=("client-1@vpn",), exit_ids=(2,)),
        ),
        site_rules=(
            site_rule(20, name="Claude", values=("anthropic.com",), allowed_exit_ids=(3,), group_id=10),
            site_rule(21, name="Global", values=("example.com",), allowed_exit_ids=(1,)),
        ),
    )
    config = _compile(routing)
    rules = config["routing"]["rules"]
    group_rule = rules[1]
    assert group_rule == {
        "type": "field",
        "domain": ["domain:anthropic.com"],
        "user": ["client-1@vpn"],
        "balancerTag": "bal-grule-20",
    }
    assert rules[2] == {
        "type": "field",
        "domain": ["domain:example.com"],
        "balancerTag": "bal-rule-21",
    }
    tags = [outbound["tag"] for outbound in config["outbounds"]]
    assert "grule-20-de-1" in tags
    assert any(item["tag"] == "bal-grule-20" for item in config["routing"]["balancers"])


def test_group_site_rule_without_exit_blocks_only_group() -> None:
    routing = _routing(
        group_routes=(
            GroupRouteSpec(id=10, name="Клиент Дмитрий", emails=("client-1@vpn",), exit_ids=(2,)),
        ),
        site_rules=(
            site_rule(20, name="off", values=("off.example",), allowed_exit_ids=(99,), group_id=10),
        ),
    )
    config = _compile(routing)
    assert config["routing"]["rules"][1] == {
        "type": "field",
        "domain": ["domain:off.example"],
        "user": ["client-1@vpn"],
        "outboundTag": "block",
    }


def test_match_route_prefers_group_site_rule() -> None:
    routing = _routing(
        group_routes=(
            GroupRouteSpec(id=10, name="Клиент Дмитрий", emails=("client-1@vpn",), exit_ids=(2,)),
        ),
        site_rules=(
            site_rule(20, name="Claude group", values=("anthropic.com",), allowed_exit_ids=(3,), group_id=10),
            site_rule(21, name="Claude global", values=("anthropic.com",), allowed_exit_ids=(1,)),
        ),
    )
    member = match_route("anthropic.com", routing, user="client-1@vpn")
    assert member.kind == "site_rule"
    assert member.rule_id == 20
    assert member.exit_ids == (3,)

    other = match_route("anthropic.com", routing, user="client-2@vpn")
    assert other.kind == "site_rule"
    assert other.rule_id == 21
    assert other.exit_ids == (1,)
