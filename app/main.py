"""Start the Kira edition."""
import sys

from app.inference.llama_server_backend import LlamaServerInferenceEngine
from app.settings.model import load_model_config
from app.settings.paths import PATHS


def main():
    from app.kira.window import run
    config = load_model_config()
    return run(PATHS.root, lambda: LlamaServerInferenceEngine(config), config.resolved_model_path.stem.split("-Instruct")[0])


if __name__ == "__main__":
    sys.exit(main())
