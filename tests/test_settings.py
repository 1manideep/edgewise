"""The settings: schema, load order and sources, strict validation, secrets, and the widening rule."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from edgewise import settings as S
from edgewise.settings import (
    AGENT_OPTIONS,
    OPTIONS,
    BoolSpec,
    DenyFloorSpec,
    EnumSpec,
    FloatSpec,
    IntSpec,
    SettingsError,
    WideningRefused,
    change,
    check,
    load,
)

NO_ENV: dict[str, str] = {}
WIDENING = [k for k, o in OPTIONS.items() if o.access == "widens"]

# The defaults of spec section 15, as the table gives them. Any change here is a change of behaviour.
SPEC_DEFAULTS: dict[str, Any] = {
    "lifecycle.enabled": "auto",
    "lifecycle.note_marks": "all",
    "lifecycle.history_param": "auto",
    "lifecycle.as_of": "now",
    "lifecycle.redirect_max_steps": 16,
    "lifecycle.skipped_line": True,
    "lifecycle.date_format": "Nov 3",
    "badges.weight": 0.5,
    "badges.show_in_brief": True,
    "badges.words.truth": "truth",
    "badges.words.verified": "verified",
    "badges.words.draft": "draft",
    "badges.words.decision": "decision",
    "badges.words.outdated": "outdated",
    "tags.show_to_agents": False,
    "tags.inline": False,
    "aliases.same_as": True,
    "pins.enabled": True,
    "conflicts.enabled": True,
    "shortcuts.enabled": True,
    "shortcuts.max_fanout": 64,
    "shortcuts.max_steps": 4,
    "memory.enabled": True,
    "memory.share": "agent",
    "memory.weight": 0.25,
    "memory.half_life_days": 14,
    "memory.max_items": 512,
    "memory.promote": "own",
    "memory.promote_uses": 5,
    "memory.promote_questions": 3,
    "proposals.enabled": True,
    "proposals.per_question": 10,
    "proposals.per_hour": 30,
    "rules.folder_file": "narrow",
    "rules.deny_floor": "auto",
    "import.front_matter_in_body": "keep",
    "import.redact_private_links": True,
    "import.batch_ids": False,
    "tiles.overlay_max": 1000,
    "trace.enabled": True,
    "trace.parents_per_level": 8,
}


def _home(tmp_path: Path) -> Path:
    return tmp_path / "home"


def _write(tmp_path: Path, text: str) -> Path:
    home = _home(tmp_path)
    home.mkdir(parents=True, exist_ok=True)
    (home / "edgewise.toml").write_text(text, encoding="utf-8")
    return home


def _error(**kw: Any) -> str:
    with pytest.raises(SettingsError) as info:
        load(env=NO_ENV, **kw)
    return str(info.value)


# Defaults reproduce today -------------------------------------------------------------------------------


def test_every_default_in_spec_section_15() -> None:
    s = load(home="/nonexistent-home", env=NO_ENV)
    for key, want in SPEC_DEFAULTS.items():
        assert s.get(key) == want, key
        assert s.source(key).layer == "default", key
    assert {k for k in OPTIONS if k in SPEC_DEFAULTS} == set(SPEC_DEFAULTS)


def test_no_file_no_env_no_flags_changes_nothing_and_reads_nothing_from_disk(tmp_path: Path) -> None:
    s = load(home=tmp_path / "absent", env=NO_ENV)
    assert not s.file_found
    assert all(v.source.layer == "default" for k, v in s.values.items() if k != "home")
    assert not (tmp_path / "absent").exists()


def test_existing_options_keep_the_values_the_commands_use_today() -> None:
    from typer.main import get_command

    from edgewise.cli import app

    cmd = get_command(app)
    s = load(home="/h", env=NO_ENV)

    def default(command: str, param: str) -> Any:
        return next(p.default for p in cmd.commands[command].params if p.name == param)  # type: ignore[attr-defined]

    assert s.get("serve.host") == default("serve", "host")
    assert s.get("serve.port") == default("serve", "port")
    assert s.get("ui.host") == default("ui", "host")
    assert s.get("ui.port") == default("ui", "port")
    assert s.get("serve.allowed_host") == ()


def test_home_follows_the_same_rule_as_Home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from edgewise import Home

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EDGEWISE_HOME", raising=False)
    assert Path(load(env=NO_ENV).get("home")) == Home().root
    monkeypatch.setenv("EDGEWISE_HOME", str(tmp_path / "e"))
    assert Path(load(env={"EDGEWISE_HOME": str(tmp_path / "e")}).get("home")) == Home().root
    assert load(env={"EDGEWISE_HOME": str(tmp_path / "e")}).source("home").layer == "env"
    assert Path(load(home=tmp_path / "f", env=NO_ENV).get("home")) == Home(tmp_path / "f").root
    assert (
        load(flags={"home": str(tmp_path / "g")}, env={"EDGEWISE_HOME": "x"}).source("home").layer == "flag"
    )
    # An empty variable counts as unset, as it does in Home.
    assert Path(load(env={"EDGEWISE_HOME": ""}).get("home")) == tmp_path / ".edgewise"


def test_model_cache_matches_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    from edgewise.embed import default_cache_dir

    monkeypatch.delenv("EDGEWISE_MODEL_CACHE", raising=False)
    assert Path(load(env=NO_ENV).get("model_cache")) == default_cache_dir()
    monkeypatch.setenv("EDGEWISE_MODEL_CACHE", "/cache/m")
    got = load(env={"EDGEWISE_MODEL_CACHE": "/cache/m"})
    assert Path(got.get("model_cache")) == default_cache_dir()
    assert got.source("model_cache").detail == "$EDGEWISE_MODEL_CACHE"


def test_agent_name_rule_is_the_one_grants_uses() -> None:
    from edgewise.grants import AGENT_NAME

    assert S.AGENT_NAME.pattern == AGENT_NAME.pattern


# Load order and sources ---------------------------------------------------------------------------------


def test_flags_beat_environment_beat_file_beat_default(tmp_path: Path) -> None:
    home = _write(tmp_path, "version = 1\n[serve]\nport = 8001\n")
    env = {"EDGEWISE_SERVE_PORT": "8002"}
    s = load(home=home, env=env)
    assert (s.get("serve.port"), s.source("serve.port").layer) == (8002, "env")
    s = load(home=home, env=env, flags={"serve.port": "8003"})
    assert (s.get("serve.port"), s.source("serve.port").layer) == (8003, "flag")
    s = load(home=home, env=env, flags={"serve.port": 8003}, forced={"serve.port": 8004})
    assert (s.get("serve.port"), s.source("serve.port").layer) == (8004, "bench")
    s = load(home=home, env=NO_ENV)
    assert (s.get("serve.port"), str(s.source("serve.port"))) == (8001, "settings file edgewise.toml:3")
    assert str(load(home=home, env=env).source("serve.port")) == "environment $EDGEWISE_SERVE_PORT"
    assert str(load(home=home, env=NO_ENV).source("serve.host")) == "default"


def test_legacy_variable_and_the_canonical_one(tmp_path: Path) -> None:
    assert load(env={"BENCH_MODEL": "m-1"}).get("bench.model") == "m-1"
    both = {"BENCH_MODEL": "m-1", "EDGEWISE_BENCH_MODEL": "m-2"}
    assert load(env=both).get("bench.model") == "m-2"
    assert load(env={"BENCH_MODEL": ""}).get("bench.model") == "claude-sonnet-5-5"


def test_format_says_where_every_value_came_from(tmp_path: Path) -> None:
    home = _write(tmp_path, "[badges]\nweight = 0.7\n")
    text = load(home=home, env={"EDGEWISE_TRACE_ENABLED": "off"}, flags={"tags.inline": "on"}).format()
    row = {line.split()[0]: line for line in text.splitlines()}
    assert "settings file edgewise.toml:2" in row["badges.weight"]
    assert "environment $EDGEWISE_TRACE_ENABLED" in row["trace.enabled"]
    assert row["tags.inline"].rstrip().endswith("flag --set")
    assert row["serve.port"].rstrip().endswith("default")


def test_bench_forces_memory_off_even_over_an_agents_own_switch(tmp_path: Path) -> None:
    home = _write(tmp_path, '[agents.product]\nmemory = true\n[agents.dex]\nlens = "decisions"\n')
    plain = load(home=home, env=NO_ENV)
    assert plain.for_agent("product").memory is True
    assert plain.for_agent("dex").lens == "decisions"
    assert plain.for_agent("nobody").memory is True
    forced = load(home=home, env=NO_ENV, forced=S.bench_forced("2026-12-01"))
    assert forced.get("lifecycle.as_of") == "2026-12-01"
    assert forced.for_agent("product").memory is False
    assert forced.for_agent("product").memory_source.layer == "bench"


def test_agent_override_beats_global_memory(tmp_path: Path) -> None:
    home = _write(tmp_path, "[memory]\nenabled = false\n[agents.product]\nmemory = true\n")
    s = load(home=home, env=NO_ENV)
    assert s.for_agent("product").memory is True
    assert s.for_agent("dex").memory is False
    flagged = load(home=home, env=NO_ENV, flags={"agents.product.memory": "off", "agents.dex.lens": "q4"})
    assert flagged.for_agent("product").memory is False
    assert flagged.for_agent("dex").lens == "q4"
    with pytest.raises(ValueError, match="not an agent name"):
        s.for_agent("Not A Name")


def test_digest_follows_values_not_sources(tmp_path: Path) -> None:
    a = load(home=tmp_path, env=NO_ENV)
    b = load(home=tmp_path, env=NO_ENV, flags={"serve.port": "7480"})
    c = load(home=tmp_path, env=NO_ENV, flags={"serve.port": "7481"})
    assert a.digest() == b.digest() != c.digest()


# Validation ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("toml", "key", "needles"),
    [
        ("[lifecycle]\nredirect_max_steps = 100\n", "lifecycle.redirect_max_steps", ["from 1 to 64", "100"]),
        ("[lifecycle]\nredirect_max_steps = 0\n", "lifecycle.redirect_max_steps", ["from 1 to 64"]),
        ("[lifecycle]\nredirect_max_steps = 2.5\n", "lifecycle.redirect_max_steps", ["whole number"]),
        ("[lifecycle]\nredirect_max_steps = true\n", "lifecycle.redirect_max_steps", ["whole number"]),
        ('[lifecycle]\nredirect_max_steps = "5"\n', "lifecycle.redirect_max_steps", ["whole number"]),
        ('[lifecycle]\nenabled = "maybe"\n', "lifecycle.enabled", ["one of auto, on, off", "'maybe'"]),
        ("[lifecycle]\nenabled = true\n", "lifecycle.enabled", ["one of auto, on, off"]),
        ("[badges]\nweight = 1.5\n", "badges.weight", ["from 0 to 1"]),
        ("[badges]\nweight = nan\n", "badges.weight", ["from 0 to 1"]),
        ('[badges]\nweight = "0.5"\n', "badges.weight", ["from 0 to 1"]),
        ('[tags]\ninline = "maybe"\n', "tags.inline", ["on or off"]),
        ("[tags]\ninline = 1\n", "tags.inline", ["on or off"]),
        ("[lifecycle]\nas_of = 2026-12-01T10:00:00\n", "lifecycle.as_of", ["now or a date"]),
        ('[lifecycle]\nas_of = "2026-02-30"\n', "lifecycle.as_of", ["now or a date"]),
        ('[lifecycle]\nas_of = "yesterday"\n', "lifecycle.as_of", ["now or a date"]),
        ('[lifecycle]\ndate_format = "3 Nov"\n', "lifecycle.date_format", ["Nov 3, 2026-11-03"]),
        ('[memory]\nshare = "region"\n', "memory.share", ["one of agent"]),
        ("[shortcuts]\nmax_steps = 5\n", "shortcuts.max_steps", ["from 2 to 4"]),
        ('[rules]\ndeny_floor = "Personal"\n', "rules.deny_floor", ["list of a folder name"]),
        ('[rules]\ndeny_floor = ["a", "a"]\n', "rules.deny_floor", ["twice"]),
        ('[badges.words]\ntruth = ""\n', "badges.words.truth", ["short word"]),
        ('[badges.words]\ndraft = "line\\nbreak"\n', "badges.words.draft", ["control"]),
        ("[serve]\nport = 70000\n", "serve.port", ["from 0 to 65,535"]),
        ('[agents.product]\nlens = "has space"\n', "agents.product.lens", ["lens name"]),
    ],
)
def test_bad_values_name_the_key_the_allowed_values_and_the_line(
    tmp_path: Path, toml: str, key: str, needles: list[str]
) -> None:
    home = _write(tmp_path, "version = 1\n" + toml)
    msg = _error(home=home)
    assert key in msg
    assert re.search(r"edgewise\.toml:\d+", msg)
    for needle in needles:
        assert needle in msg


def test_line_numbers_point_at_the_key(tmp_path: Path) -> None:
    home = _write(tmp_path, "version = 1\n\n# a comment\n[trace]\nenabled = true\nparents_per_level = 99\n")
    assert "edgewise.toml:6: trace.parents_per_level" in _error(home=home)
    home = _write(tmp_path, '"trace.parents_per_level" = 99\n')
    assert "edgewise.toml:1: trace.parents_per_level" in _error(home=home)
    home = _write(tmp_path, "[trace]\nparents_per_level = [\n  1,\n  2,\n]\ninline_oops = 1\n")
    assert "edgewise.toml:6: trace.inline_oops" in _error(home=home)


def test_all_problems_are_reported_together(tmp_path: Path) -> None:
    home = _write(
        tmp_path, "[trace]\nparents_per_level = 99\nenabled = 3\n[nope]\nx = 1\n[tags]\ninlin = true\n"
    )
    with pytest.raises(SettingsError) as info:
        load(home=home, env=NO_ENV)
    keys = {i.key for i in info.value.issues}
    assert keys == {"trace.parents_per_level", "trace.enabled", "nope", "tags.inlin"}


def test_toml_syntax_error_is_a_settings_error(tmp_path: Path) -> None:
    home = _write(tmp_path, "[trace\nenabled = ")
    msg = _error(home=home)
    assert "not valid TOML" in msg
    assert "edgewise.toml" in msg


def test_unknown_keys_are_refused_with_a_did_you_mean(tmp_path: Path) -> None:
    home = _write(tmp_path, '[tags]\nshow_to_agent = true\n[lifcycle]\nenabled = "on"\n')
    msg = _error(home=home)
    assert 'did you mean "tags.show_to_agents"' in msg
    assert 'did you mean "lifecycle"' in msg
    assert 'did you mean "lifecycle.enabled"' in _error(flags={"lifecycle.enable": "on"})
    assert "unknown key" in _error(flags={"zzzzzz": "1"})
    assert 'did you mean "lens"' in _error(home=_write(tmp_path, "[agents.product]\nlenz = 'x'\n"))
    assert "is not an agent name" in _error(home=_write(tmp_path, "[agents.Product]\nlens = 'x'\n"))


def test_unknown_environment_names_close_to_a_setting_warn_and_others_are_left_alone() -> None:
    s = load(env={"EDGEWISE_TAGS_SHOW_TO_AGENT": "on", "EDGEWISE_PROPERTY_EXAMPLES": "50"})
    assert s.get("tags.show_to_agents") is False
    assert len(s.warnings) == 1
    assert "EDGEWISE_TAGS_SHOW_TO_AGENTS" in s.warnings[0]


def test_bad_environment_value_names_the_variable() -> None:
    with pytest.raises(SettingsError) as info:
        load(env={"EDGEWISE_SERVE_PORT": "http"})
    assert str(info.value).startswith("$EDGEWISE_SERVE_PORT: serve.port: must be a whole number")


def test_a_newer_file_version_is_refused(tmp_path: Path) -> None:
    assert "reads version 1" in _error(home=_write(tmp_path, "version = 2\n"))
    assert "upgrade Edgewise" in _error(home=_write(tmp_path, "version = 2\n"))
    assert "whole number" in _error(home=_write(tmp_path, 'version = "1"\n'))
    assert load(home=_write(tmp_path, "version = 1\n"), env=NO_ENV).file_found
    assert load(home=_write(tmp_path, ""), env=NO_ENV).file_found


def test_home_cannot_come_from_the_file(tmp_path: Path) -> None:
    assert "cannot be set in the settings file" in _error(home=_write(tmp_path, 'home = "/x"\n'))
    with pytest.raises(SettingsError, match="cannot be set in the settings file"):
        change({"home": "/x"}, home=tmp_path, env=NO_ENV)


def test_type_specs_directly() -> None:
    assert BoolSpec().parse("Yes", text=True) is True
    with pytest.raises(S._Bad):
        BoolSpec().parse("Yes", text=False)
    assert IntSpec(1, 9).parse(" 7 ", text=True) == 7
    with pytest.raises(S._Bad):
        IntSpec(1, 9).parse("1_0", text=True)
    assert FloatSpec(0, 1).parse("1", text=True) == 1.0
    with pytest.raises(S._Bad):
        FloatSpec(0, 1).parse("inf", text=True)
    assert EnumSpec(("a b", "c")).parse("a b", text=True) == "a b"
    assert DenyFloorSpec(OPTIONS["rules.deny_floor"].spec.items).parse("auto", text=True) == "auto"  # type: ignore[attr-defined]


def test_parse_assignments() -> None:
    assert S.parse_assignments(["a.b=1", "c=", "d=x=y"]) == {"a.b": "1", "c": "", "d": "x=y"}
    for bad in (["novalue"], ["=1"], ["a=1", "a=2"]):
        with pytest.raises(SettingsError):
            S.parse_assignments(bad)


# Secrets ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "api_key",
        "anthropic.api_key",
        "pawl_key_secret",
        "tags.token",
        "serve.password",
        "x.Authorization",
        "bearer",
        "ui.session-id",
        "private_key",
        "aws.access_key",
        "cookie",
    ],
)
def test_secret_looking_keys_are_refused_everywhere(tmp_path: Path, key: str) -> None:
    table, _, leaf = key.rpartition(".")
    toml = f'[{table}]\n{leaf} = "x"\n' if table else f'{leaf} = "x"\n'
    msg = _error(home=_write(tmp_path, toml))
    assert "looks like a secret" in msg
    assert "unknown" not in msg
    assert "looks like a secret" in _error(flags={key: "x"})
    with pytest.raises(SettingsError, match="looks like a secret"):
        change({key: "x"}, home=tmp_path / "h", env=NO_ENV)


@pytest.mark.parametrize(
    "value",
    [
        "sk-ant-api03-abcdefghijklmnopqrstuvwxyz",
        "ghp_abcdefghijklmnopqrstuvwxyz0123",
        "AKIAABCDEFGHIJKLMNOP",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0",
        "Bearer abcdefghijkl",
        "A" * 48,
        "-----BEGIN PRIVATE KEY-----",
    ],
)
def test_secret_looking_values_are_refused(tmp_path: Path, value: str) -> None:
    assert "looks like a secret" in _error(home=_write(tmp_path, f'[bench]\nmodel = "{value}"\n'))
    assert "looks like a secret" in _error(flags={"bench.model": value})
    with pytest.raises(SettingsError, match="looks like a secret"):
        load(env={"EDGEWISE_BENCH_MODEL": value})
    with pytest.raises(SettingsError, match="looks like a secret"):
        change({"bench.model": value}, home=tmp_path / "h", env=NO_ENV)
    assert "looks like a secret" in _error(home=_write(tmp_path, f'[rules]\ndeny_floor = ["{value}"]\n'))


def test_ordinary_keys_and_values_are_not_mistaken_for_secrets() -> None:
    for key in [*OPTIONS, *(f"agents.product.{k}" for k in AGENT_OPTIONS)]:
        assert not S._secret_key(key), key
    for value in [
        "claude-sonnet-5-5",
        "127.0.0.1",
        "/Users/x/.cache/edgewise/fastembed",
        "Personal",
        "edgewise.example.com:7480",
    ]:
        assert not S._secret_value(value), value


# The widening rule --------------------------------------------------------------------------------------

WIDE_VALUES: dict[str, Any] = {
    "tags.show_to_agents": "on",
    "rules.folder_file": "trusted",
    "rules.deny_floor": "Personal,Finances",
    "import.redact_private_links": "off",
}


def test_every_widening_key_in_the_spec_is_covered() -> None:
    assert set(WIDENING) == set(WIDE_VALUES)


@pytest.mark.parametrize("key", sorted(WIDE_VALUES))
def test_a_widening_change_is_refused_without_the_owner_step(tmp_path: Path, key: str) -> None:
    home = tmp_path / "h"
    with pytest.raises(WideningRefused) as info:
        change({key: WIDE_VALUES[key]}, home=home, env=NO_ENV)
    assert key in str(info.value)
    assert "--widen" in str(info.value)
    assert not (home / "edgewise.toml").exists()
    assert not (home / "settings.key").exists()


@pytest.mark.parametrize("key", sorted(WIDE_VALUES))
def test_with_the_owner_step_it_is_written_acknowledged_and_loads(tmp_path: Path, key: str) -> None:
    home = tmp_path / "h"
    result = change({key: WIDE_VALUES[key]}, home=home, env=NO_ENV, widen=True)
    assert result.changes[0].widens
    s = load(home=home, env=NO_ENV)
    assert s.source(key).layer == "file"
    assert s.get(key) != OPTIONS[key].default
    assert "[widened]" in (home / "edgewise.toml").read_text()
    assert check(home=home, env=NO_ENV).ok


@pytest.mark.parametrize("key", sorted(WIDE_VALUES))
def test_a_hand_edited_widening_value_is_refused_at_load(tmp_path: Path, key: str) -> None:
    table, _, leaf = key.rpartition(".")
    wide = WIDE_VALUES[key]
    shown = {"on": "true", "off": "false"}.get(wide, f'"{wide}"')
    if key == "rules.deny_floor":
        shown = '["Personal", "Finances"]'
    home = _write(tmp_path, f"[{table}]\n{leaf} = {shown}\n")
    with pytest.raises(WideningRefused) as info:
        load(home=home, env=NO_ENV)
    assert f"edgewise settings set {key}" in str(info.value)
    report = check(home=home, env=NO_ENV)
    assert not report.ok
    assert key in report.widening[0]
    # It does not matter that the value is true in the file if a narrower layer overrides it.
    narrow = {
        "tags.show_to_agents": "off",
        "rules.folder_file": "narrow",
        "rules.deny_floor": "auto",
        "import.redact_private_links": "on",
    }[key]
    assert load(home=home, env=NO_ENV, flags={key: narrow}).get(key) == OPTIONS[key].spec.parse(
        narrow, text=True
    )


@pytest.mark.parametrize("key", sorted(WIDE_VALUES))
def test_flags_and_environment_need_the_per_run_owner_step(key: str) -> None:
    env = {"EDGEWISE_" + key.upper().replace(".", "_"): WIDE_VALUES[key]}
    with pytest.raises(WideningRefused, match="add --widen"):
        load(env=env)
    with pytest.raises(WideningRefused, match="add --widen"):
        load(env=NO_ENV, flags={key: WIDE_VALUES[key]})
    with pytest.raises(WideningRefused):
        load(env=NO_ENV, forced={key: WIDE_VALUES[key]})
    assert load(env=env, widen=True).source(key).layer == "env"
    assert load(env=NO_ENV, flags={key: WIDE_VALUES[key]}, widen=True).source(key).layer == "flag"


def test_the_owner_step_does_not_let_a_file_value_through(tmp_path: Path) -> None:
    home = _write(tmp_path, "[tags]\nshow_to_agents = true\n")
    with pytest.raises(WideningRefused):
        load(home=home, env=NO_ENV, widen=True)


def test_a_widened_file_copied_to_another_home_is_refused(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    change({"tags.show_to_agents": "on"}, home=a, env=NO_ENV, widen=True)
    b.mkdir()
    (b / "edgewise.toml").write_text((a / "edgewise.toml").read_text())
    with pytest.raises(WideningRefused):
        load(home=b, env=NO_ENV)
    # Even with a key of its own, home b never acknowledged this value.
    (b / "settings.key").write_bytes(b"\x01" * 32)
    with pytest.raises(WideningRefused):
        load(home=b, env=NO_ENV)


def test_a_forged_or_stale_acknowledgement_is_refused(tmp_path: Path) -> None:
    home = tmp_path / "h"
    change({"rules.folder_file": "trusted"}, home=home, env=NO_ENV, widen=True)
    path = home / "edgewise.toml"
    text = path.read_text()
    # The value changes under the same acknowledgement.
    path.write_text(text.replace('"trusted"', '"ignore"'))
    with pytest.raises(WideningRefused):
        load(home=home, env=NO_ENV)
    # The acknowledgement is garbage.
    path.write_text(re.sub(r"hmac-sha256:[0-9a-f]{64}", "hmac-sha256:" + "0" * 64, text))
    with pytest.raises(WideningRefused):
        load(home=home, env=NO_ENV)
    path.write_text(re.sub(r"hmac-sha256:[0-9a-f]{64}", "nonsense", text))
    assert "not an owner acknowledgement" in _error(home=home)
    path.write_text(text)
    assert load(home=home, env=NO_ENV).get("rules.folder_file") == "trusted"


def test_narrowing_needs_nothing_and_keeps_the_acknowledgement(tmp_path: Path) -> None:
    home = tmp_path / "h"
    change({"rules.deny_floor": "Finances"}, home=home, env=NO_ENV, widen=True)
    # Moving to a list that lifts less is narrowing relative to what the owner approved.
    result = change({"rules.deny_floor": "Personal,Finances"}, home=home, env=NO_ENV)
    assert not result.changes[0].widens  # narrower than what the owner approved, though still lifted
    assert load(home=home, env=NO_ENV).get("rules.deny_floor") == ("Personal", "Finances")
    # Going wider again needs the step.
    with pytest.raises(WideningRefused):
        change({"rules.deny_floor": "Personal"}, home=home, env=NO_ENV)
    # Back to the default needs nothing.
    change({"rules.deny_floor": "auto"}, home=home, env=NO_ENV)
    assert load(home=home, env=NO_ENV).get("rules.deny_floor") == "auto"
    assert check(home=home, env=NO_ENV).ok


def test_unset_and_narrowing_values_never_need_the_step(tmp_path: Path) -> None:
    home = tmp_path / "h"
    change({"tags.show_to_agents": "on"}, home=home, env=NO_ENV, widen=True)
    change({}, unset=["tags.show_to_agents"], home=home, env=NO_ENV)
    assert load(home=home, env=NO_ENV).get("tags.show_to_agents") is False
    assert "[widened]" not in (home / "edgewise.toml").read_text()
    change({"tags.show_to_agents": "off", "import.redact_private_links": "on"}, home=home, env=NO_ENV)


def test_dropping_an_agents_lens_is_widening(tmp_path: Path) -> None:
    home = tmp_path / "h"
    change({"agents.product.lens": "decisions"}, home=home, env=NO_ENV)
    with pytest.raises(WideningRefused, match="lens would be dropped"):
        change({}, unset=["agents.product.lens"], home=home, env=NO_ENV)
    with pytest.raises(WideningRefused):
        change({"agents.product.lens": "none"}, home=home, env=NO_ENV)
    change({}, unset=["agents.product.lens"], home=home, env=NO_ENV, widen=True)
    assert load(home=home, env=NO_ENV).for_agent("product").lens is None
    # Setting one is narrowing: free.
    change({"agents.product.lens": "q4"}, home=home, env=NO_ENV)


def test_pending_unacknowledged_values_must_be_dealt_with_first(tmp_path: Path) -> None:
    home = _write(tmp_path, "[tags]\nshow_to_agents = true\n")
    with pytest.raises(WideningRefused, match="show_to_agents"):
        change({"tags.inline": "on"}, home=home, env=NO_ENV, widen=False)
    # The step on an unrelated change does not launder the pending one.
    with pytest.raises(WideningRefused, match="show_to_agents"):
        change({"tags.inline": "on"}, home=home, env=NO_ENV, widen=True)
    # Re-applying that very value with the step is how the owner accepts it.
    change({"tags.show_to_agents": "on"}, home=home, env=NO_ENV, widen=True)
    assert load(home=home, env=NO_ENV).get("tags.show_to_agents") is True


def test_check_reports_everything_without_raising(tmp_path: Path) -> None:
    home = _write(tmp_path, "[tags]\nshow_to_agents = true\ninlin = 1\n[trace]\nparents_per_level = 99\n")
    report = check(home=home, env=NO_ENV)
    assert not report.ok
    assert len(report.issues) == 2
    text = report.format()
    assert "edgewise.toml:3" in text
    assert check(home=tmp_path / "none", env=NO_ENV).ok
    assert "no settings file" in check(home=tmp_path / "none", env=NO_ENV).format()


def test_stale_acknowledgements_are_a_warning(tmp_path: Path) -> None:
    home = tmp_path / "h"
    change({"tags.show_to_agents": "on"}, home=home, env=NO_ENV, widen=True)
    path = home / "edgewise.toml"
    path.write_text(path.read_text().replace("show_to_agents = true", "show_to_agents = false"))
    assert load(home=home, env=NO_ENV).warnings
    assert check(home=home, env=NO_ENV).warnings


# Writing ------------------------------------------------------------------------------------------------


def test_change_writes_atomically_in_the_standard_form(tmp_path: Path) -> None:
    home = tmp_path / "h"
    result = change(
        {
            "serve.port": "9000",
            "badges.words.truth": "Verified fact",
            "lifecycle.as_of": "2026-12-01",
            "serve.allowed_host": "a.example.com,b.example.com:7480",
            "model_cache": "/tmp/m",
            "agents.product.memory": "off",
        },
        home=home,
        env=NO_ENV,
    )
    text = (home / "edgewise.toml").read_text()
    assert text == result.text
    assert text.startswith("# Edgewise settings.")
    assert "version = 1" in text
    assert "/tmp/m" in text
    assert [p.name for p in home.iterdir()] == ["edgewise.toml"]
    assert (home / "edgewise.toml").stat().st_mode & 0o777 == 0o600
    s = load(home=home, env=NO_ENV)
    assert s.get("serve.port") == 9000
    assert s.get("badges.words.truth") == "Verified fact"
    assert s.get("lifecycle.as_of") == "2026-12-01"
    assert s.get("serve.allowed_host") == ("a.example.com", "b.example.com:7480")
    assert s.get("model_cache") == "/tmp/m"
    assert s.for_agent("product").memory is False


def test_change_refuses_bad_input_and_writes_nothing(tmp_path: Path) -> None:
    home = tmp_path / "h"
    change({"serve.port": "9000"}, home=home, env=NO_ENV)
    before = (home / "edgewise.toml").read_text()
    with pytest.raises(SettingsError) as info:
        change(
            {"serve.port": "99999", "tags.inlin": "on", "bench.model": "ok"},
            unset=["nope"],
            home=home,
            env=NO_ENV,
        )
    assert {i.key for i in info.value.issues} == {"serve.port", "tags.inlin", "nope"}
    assert (home / "edgewise.toml").read_text() == before


def test_change_dry_run_and_no_op(tmp_path: Path) -> None:
    home = tmp_path / "h"
    result = change({"tags.show_to_agents": "on"}, home=home, env=NO_ENV, widen=True, dry_run=True)
    assert result.changes
    assert not (home / "edgewise.toml").exists()
    assert not (home / "settings.key").exists()
    change({"serve.port": "9000"}, home=home, env=NO_ENV)
    mtime = (home / "edgewise.toml").stat().st_mtime_ns
    assert change({"serve.port": "9000"}, home=home, env=NO_ENV).changes == ()
    assert (home / "edgewise.toml").stat().st_mtime_ns == mtime


def test_change_will_not_rewrite_a_broken_file(tmp_path: Path) -> None:
    home = _write(tmp_path, "[trace]\nparents_per_level = 99\n")
    with pytest.raises(SettingsError, match="parents_per_level"):
        change({"serve.port": "9000"}, home=home, env=NO_ENV)


def test_change_describes_itself(tmp_path: Path) -> None:
    home = tmp_path / "h"
    out = change({"serve.port": "9000", "tags.show_to_agents": "on"}, home=home, env=NO_ENV, widen=True)
    lines = [c.describe() for c in out.changes]
    assert "serve.port: 7480 -> 9000" in lines
    assert "tags.show_to_agents: off -> on  (widens access)" in lines


def test_a_corrupt_ack_key_is_never_overwritten(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home.mkdir()
    (home / "settings.key").write_bytes(b"short")
    with pytest.raises(SettingsError, match="not a 32-byte key"):
        change({"tags.show_to_agents": "on"}, home=home, env=NO_ENV, widen=True)
    assert (home / "settings.key").read_bytes() == b"short"


# Properties ---------------------------------------------------------------------------------------------

HYP = settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow])
TEXT_KEYS = {
    "bench.model": st.from_regex(r"[a-z][a-z0-9.-]{0,30}", fullmatch=True),
    "serve.host": st.sampled_from(["127.0.0.1", "localhost", "::1", "0.0.0.0"]),
    "ui.host": st.sampled_from(["127.0.0.1", "localhost", "::1"]),
    "model_cache": st.from_regex(r"/[a-z]{1,10}(/[a-z]{1,10}){0,3}", fullmatch=True),
}
for _w in ("truth", "verified", "draft", "decision", "outdated"):
    TEXT_KEYS[f"badges.words.{_w}"] = st.from_regex(r"[A-Za-z][A-Za-z ]{0,10}[A-Za-z]", fullmatch=True)
LIST_ITEM = st.from_regex(r"[A-Za-z][A-Za-z0-9 _-]{0,10}[A-Za-z0-9]", fullmatch=True)
HOST_ITEM = st.from_regex(r"[a-z]{1,8}(\.[a-z]{1,8}){1,2}(:[0-9]{2,5})?", fullmatch=True)


def strategy_for(key: str) -> st.SearchStrategy[Any]:
    opt = OPTIONS[key]
    spec = opt.spec
    if key in TEXT_KEYS:
        return TEXT_KEYS[key]
    if key == "serve.allowed_host":
        return st.lists(HOST_ITEM, max_size=4, unique=True).map(tuple)
    if isinstance(spec, BoolSpec):
        return st.booleans()
    if isinstance(spec, IntSpec):
        return st.integers(spec.low, spec.high)
    if isinstance(spec, FloatSpec):
        return st.floats(spec.low, spec.high, allow_nan=False, allow_infinity=False)
    if isinstance(spec, EnumSpec):
        return st.sampled_from(spec.choices)
    if isinstance(spec, S.AsOfSpec):
        return st.one_of(st.just("now"), st.dates().map(lambda d: d.isoformat()))
    if isinstance(spec, DenyFloorSpec):
        return st.one_of(st.just("auto"), st.lists(LIST_ITEM, max_size=5, unique=True).map(tuple))
    raise AssertionError(f"no strategy for {key}")


FILE_KEYS = sorted(k for k, o in OPTIONS.items() if o.file_ok)


def as_text(value: Any) -> str:
    """The value the way a person types it on a command line."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, tuple):
        return ",".join(value)
    return str(value)


LOAD_ORDER_LAYERS = ["file", "env", "flag", "bench"]


@st.composite
def load_order_cases(draw: st.DrawFn) -> tuple[str, dict[str, Any]]:
    """One neutral setting and, for each layer, a value or nothing."""
    key = draw(st.sampled_from([k for k in FILE_KEYS if OPTIONS[k].access == "neutral"]), label="key")
    values = {
        layer: draw(st.one_of(st.none(), strategy_for(key)), label=layer) for layer in LOAD_ORDER_LAYERS
    }
    return key, values


@HYP
@given(case=load_order_cases())
# A list setting given an empty list in the environment: the variable's text is empty, and an empty
# variable counts as unset (docs/settings.md), so it must not outrank the file or the default.
@example(case=("serve.allowed_host", {"file": None, "env": (), "flag": None, "bench": None}))
@example(case=("serve.allowed_host", {"file": ("a.b",), "env": (), "flag": None, "bench": None}))
def test_property_load_order(case: tuple[str, dict[str, Any]]) -> None:
    key, given_values = case
    layers = LOAD_ORDER_LAYERS
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "h"
        if given_values["file"] is not None:
            change({key: given_values["file"]}, home=home, env=NO_ENV)
        env = {}
        if given_values["env"] is not None:
            env[OPTIONS[key].env_names()[0]] = as_text(given_values["env"])
        flags = {} if given_values["flag"] is None else {key: as_text(given_values["flag"])}
        forced = {} if given_values["bench"] is None else {key: given_values["bench"]}
        s = load(home=home, env=env, flags=flags, forced=forced)
        spec = OPTIONS[key].spec

        def set_in(layer: str) -> bool:
            if given_values[layer] is None:
                return False
            return not (
                layer == "env" and env[OPTIONS[key].env_names()[0]] == ""
            )  # an empty variable is unset

        won = next((layer for layer in reversed(layers) if set_in(layer)), None)
        if won is None:
            assert s.source(key).layer == "default"
            assert s.get(key) == OPTIONS[key].default_value()
        else:
            assert s.source(key).layer == won
            assert s.get(key) == spec.parse(given_values[won], text=True)
        assert str(s.source(key)).split()[0] in {"default", "settings", "environment", "flag", "forced"}


@HYP
@given(
    key=st.sampled_from([k for k in FILE_KEYS if isinstance(OPTIONS[k].spec, IntSpec)]),
    n=st.integers(-(10**6), 10**6),
)
def test_property_ints_are_accepted_exactly_inside_the_range(key: str, n: int) -> None:
    spec = OPTIONS[key].spec
    assert isinstance(spec, IntSpec)
    inside = spec.low <= n <= spec.high
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        table, _, leaf = key.rpartition(".")
        (home / "edgewise.toml").write_text(f"[{table}]\n{leaf} = {n}\n" if table else f"{leaf} = {n}\n")
        if inside:
            assert load(home=home, env=NO_ENV).get(key) == n
        else:
            with pytest.raises(SettingsError) as info:
                load(home=home, env=NO_ENV)
            assert key in str(info.value)
            assert f"{spec.low:,}" in str(info.value)
            assert f"{spec.high:,}" in str(info.value)
        if inside:
            assert load(home=tmp, env=NO_ENV, flags={key: str(n)}).get(key) == n
        else:
            with pytest.raises(SettingsError, match=re.escape(key)):
                load(home=tmp, env=NO_ENV, flags={key: str(n)})


@HYP
@given(
    key=st.sampled_from([k for k in FILE_KEYS if isinstance(OPTIONS[k].spec, FloatSpec)]),
    x=st.floats(allow_nan=True, allow_infinity=True),
)
def test_property_floats_are_accepted_exactly_inside_the_range(key: str, x: float) -> None:
    spec = OPTIONS[key].spec
    assert isinstance(spec, FloatSpec)
    inside = spec.low <= x <= spec.high
    if inside:
        assert spec.parse(x, text=False) == x
    else:
        with pytest.raises(S._Bad, match="from 0 to 1"):
            spec.parse(x, text=False)


@HYP
@given(
    word=st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=30).map(
        lambda t: t.replace('"', "x").replace("\\", "y")
    )
)
def test_property_unknown_keys_are_always_refused_and_named(word: str) -> None:
    key = "zq." + word.replace(".", "_")
    assume(key not in OPTIONS and not S._secret_key(key))
    assert key in _error(flags={key: "1"})


@HYP
@given(
    pre=st.sampled_from(["", "my_", "x-", "SERVE_"]),
    word=st.sampled_from(
        ["secret", "token", "password", "api_key", "apikey", "credential", "bearer", "private_key"]
    ),
    post=st.sampled_from(["", "_1", "-x", "s"]),
)
def test_property_secret_keys_are_never_accepted(pre: str, word: str, post: str) -> None:
    key = f"{pre}{word}{post}"
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / "edgewise.toml").write_text(f'{key} = "v"\n')
        assert "looks like a secret" in _error(home=home)
        assert "looks like a secret" in _error(flags={key: "v"})
        with pytest.raises(SettingsError, match="looks like a secret"):
            change({key: "v"}, home=home / "other", env=NO_ENV)


@HYP
@given(data=st.data())
def test_property_change_then_load_round_trips(data: st.DataObject) -> None:
    keys = data.draw(st.lists(st.sampled_from(FILE_KEYS), min_size=1, max_size=8, unique=True))
    updates = {k: data.draw(strategy_for(k), label=k) for k in keys}
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "h"
        change(
            {k: (v if not isinstance(v, tuple) else ",".join(v)) for k, v in updates.items()},
            home=home,
            env=NO_ENV,
            widen=True,
        )
        s = load(home=home, env=NO_ENV)
        for k, v in updates.items():
            want = OPTIONS[k].spec.parse(v, text=True)
            assert s.get(k) == want, k
            assert s.source(k).layer == "file"
        assert check(home=home, env=NO_ENV).ok
        # And a second identical change is a no-op.
        assert change({k: as_text(v) for k, v in updates.items()}, home=home, env=NO_ENV).changes == ()


@HYP
@given(
    key=st.sampled_from(sorted(WIDE_VALUES)),
    garbage=st.one_of(
        st.none(),
        st.text(max_size=20).filter(
            lambda t: '"' not in t and "\\" not in t and "\n" not in t and "\r" not in t
        ),
        st.from_regex(r"hmac-sha256:[0-9a-f]{64}", fullmatch=True),
    ),
)
def test_property_a_widening_file_value_never_loads_without_this_homes_acknowledgement(
    key: str, garbage: str | None
) -> None:
    table, _, leaf = key.rpartition(".")
    shown = {
        "tags.show_to_agents": "true",
        "rules.folder_file": '"trusted"',
        "rules.deny_floor": "[]",
        "import.redact_private_links": "false",
    }[key]
    ack = "" if garbage is None else f'\n[widened]\n"{key}" = "{garbage}"\n'
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / "edgewise.toml").write_text(f"[{table}]\n{leaf} = {shown}\n{ack}")
        with pytest.raises(SettingsError):  # WideningRefused, or a malformed acknowledgement
            load(home=home, env=NO_ENV)
        # Even with a key of the home's own, a guessed acknowledgement is not the keyed one.
        (home / "settings.key").write_bytes(b"k" * 32)
        with pytest.raises(SettingsError):
            load(home=home, env=NO_ENV)
        assert check(home=home, env=NO_ENV).ok is False


@HYP
@given(
    key=st.sampled_from(sorted(WIDE_VALUES)),
    layer=st.sampled_from(["flag", "env", "bench"]),
)
def test_property_a_widening_run_value_needs_the_flag(key: str, layer: str) -> None:
    value = WIDE_VALUES[key]
    kwargs: dict[str, Any] = {}
    if layer == "flag":
        kwargs["flags"] = {key: value}
    elif layer == "env":
        kwargs["env"] = {OPTIONS[key].env_names()[0]: value}
    else:
        kwargs["forced"] = {key: value}
    kwargs.setdefault("env", NO_ENV)
    with pytest.raises(WideningRefused):
        load(home="/nonexistent", **kwargs)
    assert load(home="/nonexistent", widen=True, **kwargs).source(key).layer == layer
