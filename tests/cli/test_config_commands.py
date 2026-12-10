from collections.abc import Callable

import pytest
from click.testing import CliRunner, Result
from pydantic import SecretStr

from kavzi_trader.cli.commands.config import config_command
from kavzi_trader.config import AppConfig

_BINANCE_KEY = "binance-key-VALUE-1"
_BINANCE_SECRET = "binance-secret-VALUE-2"  # noqa: S105 - fake test value
_OPENROUTER_KEY = "openrouter-key-VALUE-3"
_ANTHROPIC_KEY = "anthropic-key-VALUE-4"


@pytest.fixture
def make_config(llm_app_config: AppConfig) -> Callable[..., AppConfig]:
    def _make(
        binance_key: str = _BINANCE_KEY,
        anthropic_key: str = _ANTHROPIC_KEY,
    ) -> AppConfig:
        base = llm_app_config
        return base.model_copy(
            update={
                "api": base.api.model_copy(
                    update={
                        "binance": base.api.binance.model_copy(
                            update={
                                "api_key": SecretStr(binance_key),
                                "api_secret": SecretStr(_BINANCE_SECRET),
                            },
                        ),
                    },
                ),
                "brain": base.brain.model_copy(
                    update={
                        "openrouter_api_key": SecretStr(_OPENROUTER_KEY),
                        "anthropic_api_key": SecretStr(anthropic_key),
                    },
                ),
            },
        )

    return _make


def _run(config: AppConfig, *args: str) -> Result:
    # Non-standalone keeps ClickException on result.exception: pytest's log_cli
    # swaps stderr when the command logs, so result.output would come back empty.
    return CliRunner().invoke(
        config_command,
        ["--validate", *args],
        obj={"app_config": config},
        standalone_mode=False,
    )


def test_validate_output_contains_no_secret_values(
    make_config: Callable[..., AppConfig],
) -> None:
    result = _run(make_config())

    assert result.exit_code == 0
    for secret in (_BINANCE_KEY, _BINANCE_SECRET, _OPENROUTER_KEY, _ANTHROPIC_KEY):
        assert secret not in result.output
    assert "valid" in result.output.lower()


def test_validate_fails_when_live_secrets_missing(
    make_config: Callable[..., AppConfig],
) -> None:
    result = _run(make_config(binance_key=""))

    assert result.exit_code != 0
    assert "KT_BINANCE_API_KEY" in str(result.exception)


def test_validate_paper_does_not_need_binance_keys(
    make_config: Callable[..., AppConfig],
) -> None:
    result = _run(make_config(binance_key=""), "--paper")

    assert result.exit_code == 0


@pytest.mark.parametrize("mode_args", [(), ("--paper",)])
def test_validate_fails_without_the_key_of_the_shipped_provider(
    make_config: Callable[..., AppConfig],
    mode_args: tuple[str, ...],
) -> None:
    # Every shipped agent, the synthesizer included, runs on the Anthropic API.
    result = _run(make_config(anthropic_key=""), *mode_args)

    assert result.exit_code != 0
    assert "KT_ANTHROPIC_API_KEY" in str(result.exception)
