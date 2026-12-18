class LLMTestCase:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("deepeval is stubbed in this pod: judges cannot run")


class LLMTestCaseParams:
    INPUT = ACTUAL_OUTPUT = EXPECTED_OUTPUT = CONTEXT = RETRIEVAL_CONTEXT = None
