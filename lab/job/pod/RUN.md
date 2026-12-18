# Run configuration

This file (`/job/pod/RUN.md`) overrides any other text. If any other file
names a different model, floor, host pin, loop setting or limit, this file
wins.

- system_model: openrouter/openai/gpt-oss-120b
- simulator_model: openrouter/deepseek/deepseek-v4-flash
- agent_model: openrouter/meta/muse-ember
- agent_model_questions: openrouter/meta/muse-ember
- host_pin: deepinfra/bf16:DeepInfra
- floor: floor-oss.jsonl
- loop: on
- segment_min: 45
- max_calls: 150
- max_rows_per_hour: 2000

Replay must use `--loop on`, matching the `loop` value above (`on`).
The floor file was made with the loop off. With `--loop on`, run the unchanged classifier with `--loop on` too (no `--variant`) and compare against that, not against the floor.
