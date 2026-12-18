# source this before any lab.py or eval_runner.py run:  . /job/pod/eval-env.sh
# Everything goes through the free-model gate; there is no key in this pod. Override a model in your shell only for a
# separate comparison (--out).
export SYSTEM_MODEL="${SYSTEM_MODEL:-openrouter/openai/gpt-oss-120b}"   # chat under test (reasoning off by default for nvidia/)
export SIMULATOR_MODEL="${SIMULATOR_MODEL:-openrouter/deepseek/deepseek-v4-flash}"                     # the patient
export OPENAI_BASE_URL="${OMNIROUTE_URL}/v1"
export OPENAI_API_KEY="via-gate"
export OPENAI_MODEL="$SYSTEM_MODEL"
export EVAL_SYSTEM_PROVIDER=openai
export EVAL_SIMULATOR_PROVIDER=openai
export EVAL_SIMULATOR_MODEL="$SIMULATOR_MODEL"
# Host pin of the gate run, for the system model. The router rejected this field on free models; clear it if it rejects paid ones.
# eval_runner.py builds the patient without a pin.
export EVAL_SYSTEM_HOST_PIN="deepinfra/bf16:DeepInfra"
export EVAL_SIMULATOR_HOST_PIN=""
# Free models are slow: the harness default of 30 s fails (300 is the maximum it accepts).
export LLM_TIMEOUT_SECONDS=300
# The harness overwrites GRAPH_RAG_PROVIDER with the arm name (a null provider). eval_runner.py uses this one instead,
# the same for both arms. Production's default is "off"; override only with a new --out.
export EVAL_GRAPH_PROVIDER="${EVAL_GRAPH_PROVIDER:-static}"
export SIM_MIN_GAP_S="${SIM_MIN_GAP_S:-10}"   # seconds between patient calls (Groq free tier, about 7k tokens a minute)
export PYTHONPATH="/job/pod/stubs${PYTHONPATH:+:$PYTHONPATH}"   # deepeval stand-in
export SITUATION_SUMMARY_ENABLED=false
export UPSTASH_REDIS_URL="${UPSTASH_REDIS_URL:-redis://redis:6379/0}"
# the app reads these at import; well-formed dummies, nothing connects to them
export SUPABASE_URL="http://localhost:54321"
export SUPABASE_SERVICE_ROLE_KEY="dummy-not-a-real-credential"
export PYTHONDONTWRITEBYTECODE=1
