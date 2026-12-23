# Public comment analytics quick start

Use this Python toolkit to count public comments, spot repeated wording, and find the submissions behind your results. Journalists, researchers, and citizens can start with the sample below and then use a CSV they already have. The sample and CSV analysis run on your computer without a Regulations.gov API key. The tools work in Python scripts and notebooks.

## 1. Install the Python tools

Open a terminal in the folder where you’ll work. Use your existing virtual environment if
you have one. If the analytics extra is already installed, skip this section.
[Get Python](https://www.python.org/downloads/)

### With pip

If you need a virtual environment, create and activate one.

**macOS or Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
```

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install the tools directly from GitHub. The `[analytics]` extra enables the analytics tools.

```sh
python -m pip install "regulations-public-comments[analytics] @ https://github.com/willjobs/regulations-public-comments/archive/refs/heads/master.zip"
```

If you have a wheel (an installable file ending in `.whl`), you can install it with the same extras. Substitute your actual filename.

```sh
python -m pip install "./regulations_public_comments-2.0.0-py3-none-any.whl[analytics]"
```

### With uv

Run `uv venv` if you need an environment, then install the tools. [Get uv](https://docs.astral.sh/uv/getting-started/installation/)

```sh
uv pip install "regulations-public-comments[analytics] @ https://github.com/willjobs/regulations-public-comments/archive/refs/heads/master.zip"
```

If you have a wheel, substitute its filename and run the following install command instead.

```sh
uv pip install "./regulations_public_comments-2.0.0-py3-none-any.whl[analytics]"
```

Use `[analytics,projection]` in the install command to add UMAP map coordinates.

## 2. Download the text model (optional)

For search by meaning or automatic topic discovery, use `[analytics,inference]` in the install command. The local model needs ONNX Runtime in your environment. Then run the model setup command. [Runtime compatibility](analytics-validation.md#verified-runtimes)

**pip**

```sh
python -m regulations_public_comments.analytics.setup_model
```

**uv**

```sh
uv run --no-project python -m regulations_public_comments.analytics.setup_model
```

It downloads about **24 MB** from Hugging Face, including the 23 MB model and its tokenizer. The files are checked, saved in your home directory, and reused when you run the command again. After setup, `MiniLMProvider()` finds them automatically and runs locally. You can skip this step for counts, repeated wording, and keyword search.

## 3. Try it on three sample comments

Save the following as `explore_comments.py`. In the same terminal, run `python explore_comments.py` with pip or `uv run --no-project python explore_comments.py` with uv.

```python
from regulations_public_comments.analytics import (
    Comment,
    build_search_index,
    group_similar_comments,
    summarize_comments,
)

comments = [
    Comment("sample-01", "Please restore the river's wetlands."),
    Comment("sample-02", "Please restore the river's wetlands."),
    Comment("sample-03", "Add an evening bus service."),
]

groups = group_similar_comments(comments)
counts = summarize_comments(comments, duplicates=groups)
print(f"{counts.submissions} submissions")
print(f"{counts.distinct_messages} distinct messages")
print(f"{counts.repeated} submissions with repeated wording")

comments_by_id = {comment.id: comment for comment in comments}
with build_search_index(comments) as search:
    for hit in search.query("wetlands", mode="keyword").hits:
        print(hit.record_id, hit.evidence.text)
        source_url = comments_by_id[hit.record_id].source_url
        if source_url:
            print(source_url)
```

The sample has **3 submissions**, **2 distinct messages**, and **2 submissions with repeated wording**. The keyword search lists both matching submission IDs. The repeated wording counts each submission, including the first copy. The distinct-message count treats those two copies as one message.

## 4. Use a comment export

If you have a CSV made by the Regulations.gov downloader, place it next to the script. Add these imports and replace the sample `comments = [...]` block with the following. Change the filename and the search term to match your project.

```python
from regulations_public_comments.analytics import comments_from_csv

comments = comments_from_csv("comments.csv")
```

For a downloader CSV, the script prints the Regulations.gov link under each match. Repeated wording can point to a form-letter campaign. Read a representative comment and check its source before drawing conclusions. Records with missing inline text still count as submissions. Keyword and topic analysis of these exports use the inline text, and attachments can be counted when their metadata is available. The [scheduled Explorer workflow](explorer-launch.md#automatic-featured-analyses) also analyzes extracted attachment text.

[Regulations.gov downloader instructions](../README.md) · [Advanced reference and local model example](analytics-reference.md) · [Validation results](analytics-validation.md)
