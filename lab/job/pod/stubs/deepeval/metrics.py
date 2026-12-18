def __getattr__(name):
    class Unavailable:
        def __init__(self, *args, **kwargs):
            raise RuntimeError(f"deepeval is stubbed in this pod: {name} cannot run")

    return Unavailable
