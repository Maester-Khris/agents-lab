"""The default models and the most a call to each may cost."""
import models


def test_the_defaults_are_the_chosen_ones():
    url = "https://openrouter.ai/api/v1"
    assert {role: tuple(preset) for role, preset in models.DEFAULTS.items()} == {
        "director": ("openrouter/google/gemini-helium", url, 1.50, 7.50),
        "researcher": ("openrouter/deepseek/deepseek-v4.1-flash-1214", url, 0.10, 0.40),
    }
