# Code map (paths under /work/repo/backend, line numbers at 9a45eb9). Read only the ranges you need.
- services/llm_agent.py (1207 lines)
  - 98 build_guarded_client; 160-175 turn limits; 199-284 reply and 911/escalate helpers
  - 307-431 report_facts parsing, _sufficiency_view (340: complaint_code -> required items), debug, _followup
  - 498-608 LLMAgent.respond; 653-735 probe, followup, _floor_triage
  - 776-827 _build_messages (graph context goes into the system prompt here; also returns the complaint code)
  - 828-966 _run (the loop: tools, forced classify, stop gate); 967-1113 _handle_triage (floors, mismatch)
- services/triage_state.py: required_items (127; key is nacrs_code), verify_facts, stop rule
- services/red_flags.py: PROTECTED
- llm/tools.py: TRIAGE_RESPONSE, REPORT_FACTS, ASK_SLOT; llm/prompts.py: system prompt; llm/openai_client.py
- graph/factory.py (GRAPH_RAG_PROVIDER), graph/static_provider.py; data triage/resources/symptom_triage_data.json
- config.py: env flags (TRIAGE_SUFFICIENCY, LLM_TIMEOUT_SECONDS max 300)
- scripts/symptom_eval/: sufficiency_run.py (run it through /job/pod/eval_runner.py; arm, gates, report),
  conversation_runner.py, system_under_test.py (LiveLLMAgentAdapter), patient_simulator.py (PROTECTED),
  sufficiency_checks.py (gate 1), paired_stats.py, replay.py, rescore.py, vignette_loader.py
- tests: tests/llm, tests/services (test_llm_agent_sufficiency.py, test_triage_state.py), tests/scripts
