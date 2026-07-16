from pathlib import Path
from test_generation import rerun_and_compare

if __name__ == "__main__":
    output_dir = Path(__file__).parent.parent / "generated_tests"
    rerun_and_compare(output_dir)