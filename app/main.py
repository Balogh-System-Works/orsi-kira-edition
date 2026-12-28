"""Start the Kira edition."""
import sys

from app.inference.llama_server_backend import LlamaServerInferenceEngine
from app.settings.model import load_model_config
from app.settings.paths import PATHS


def main():
    from app.kira.window import run
    return run(PATHS.root, lambda: LlamaServerInferenceEngine(load_model_config()))


if __name__ == "__main__":
    sys.exit(main())
