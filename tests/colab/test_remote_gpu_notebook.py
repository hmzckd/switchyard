import json
from pathlib import Path
from typing import Any

import pytest

NOTEBOOK = Path(__file__).parents[2] / "colab" / "remote-gpu.ipynb"


def code_cells() -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
    return [cell for cell in cells if cell["cell_type"] == "code"]


@pytest.mark.parametrize("index", range(len(code_cells())))
def test_every_code_cell_compiles(index: int) -> None:
    source = "".join(code_cells()[index]["source"])

    compile(source, f"{NOTEBOOK.name} cell {index}", "exec")


def test_the_notebook_is_saved_without_outputs() -> None:
    for cell in code_cells():
        assert cell["outputs"] == []
        assert cell["execution_count"] is None


def test_the_notebook_starts_the_script_that_is_in_the_repository() -> None:
    sources = "".join("".join(cell["source"]) for cell in code_cells())

    assert '"colab" / "serve-vllm.sh"' in sources
    assert (NOTEBOOK.parent / "serve-vllm.sh").is_file()
