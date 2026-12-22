from retrieval.chunker import chunk_file, chunk_markdown, chunk_sql, chunk_yaml, slugify, split_long

MD = """\
Intro line before any heading.

# Title

## Context

Why this was needed.

```sql
# not a heading, this is inside a code block
select 1;
```

## Decision

What was decided.

### Detail

A detail.

## Decision

A second section with the same name.

## Empty parent

### Child

Only the child has text.
"""


def by_id(chunks):
    return {c.id: c for c in chunks}


def test_markdown_one_chunk_per_section_with_anchor_and_lines():
    chunks = by_id(chunk_markdown("docs/a.md", MD))
    assert list(chunks) == [
        "docs/a.md",
        "docs/a.md#context",
        "docs/a.md#decision",
        "docs/a.md#detail",
        "docs/a.md#decision-1",
        "docs/a.md#child",
    ]
    context = chunks["docs/a.md#context"]
    assert (context.start_line, context.end_line) == (5, 12)
    assert context.text.startswith("## Context\n\nWhy this was needed.")
    assert context.text.endswith("```")
    assert context.kind == "markdown" and (context.part, context.parts) == (1, 1)


def test_markdown_text_before_the_first_heading_is_a_chunk_without_anchor():
    first = chunk_markdown("docs/a.md", MD)[0]
    assert (first.anchor, first.text, first.start_line, first.end_line) == (
        "",
        "Intro line before any heading.",
        1,
        1,
    )


def test_markdown_heading_inside_a_code_block_is_not_a_section():
    assert not any("not-a-heading" in c.id for c in chunk_markdown("docs/a.md", MD))


def test_markdown_section_ends_at_the_next_heading_of_any_level():
    decision = by_id(chunk_markdown("docs/a.md", MD))["docs/a.md#decision"]
    assert decision.text == "## Decision\n\nWhat was decided."


def test_markdown_context_is_the_trail_of_headings():
    chunks = by_id(chunk_markdown("docs/a.md", MD))
    assert chunks["docs/a.md#detail"].context == "docs/a.md › Title › Decision › Detail"
    assert chunks["docs/a.md#child"].context == "docs/a.md › Title › Empty parent › Child"
    assert chunks["docs/a.md#decision-1"].context == "docs/a.md › Title › Decision"


def test_markdown_heading_with_only_subsections_gives_no_chunk():
    ids = [c.id for c in chunk_markdown("docs/a.md", MD)]
    assert "docs/a.md#title" not in ids and "docs/a.md#empty-parent" not in ids


def test_slug_follows_github():
    assert slugify("0004. Append-only raw layer, and SCD2 (not dbt snapshots)") == (
        "0004-append-only-raw-layer-and-scd2-not-dbt-snapshots"
    )
    assert slugify("The `fct_sales_line` grain") == "the-fct_sales_line-grain"
    assert slugify("See [the spec](specs/x.md)") == "see-the-spec"


def test_every_line_of_text_is_at_the_lines_it_claims():
    lines = MD.split("\n")
    for chunk in chunk_markdown("docs/a.md", MD):
        assert chunk.text == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])


DBT = """\
version: 2

models:
  - name: dim_product
    description: >
      Products, SCD Type 2.
    columns:
      - name: product_key
        description: Version surrogate key.

  # a comment between two models
  - name: dim_branch
    description: Branches.

seeds:
  - name: holidays
    description: Public holidays.
"""


def test_dbt_yaml_one_chunk_per_named_item():
    chunks = by_id(chunk_yaml("warehouse/models/_m.yml", DBT))
    assert list(chunks) == [
        "warehouse/models/_m.yml#dim_product",
        "warehouse/models/_m.yml#dim_branch",
        "warehouse/models/_m.yml#holidays",
    ]
    product = chunks["warehouse/models/_m.yml#dim_product"]
    assert product.kind == "dbt"
    assert product.context == "warehouse/models/_m.yml › model dim_product"
    assert product.text.startswith("  - name: dim_product")
    assert "product_key" in product.text and "dim_branch" not in product.text
    assert chunks["warehouse/models/_m.yml#holidays"].context == "warehouse/models/_m.yml › seed holidays"


def test_dbt_yaml_lines_match_the_file():
    lines = DBT.split("\n")
    for chunk in chunk_yaml("warehouse/models/_m.yml", DBT):
        assert chunk.text == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
    branch = by_id(chunk_yaml("warehouse/models/_m.yml", DBT))["warehouse/models/_m.yml#dim_branch"]
    assert (branch.start_line, branch.end_line) == (12, 13)


def test_other_yaml_is_one_chunk():
    chunks = chunk_yaml("warehouse/dbt_project.yml", "name: pharmacy\nprofile: pharmacy\n")
    assert [(c.id, c.kind, c.text) for c in chunks] == [
        ("warehouse/dbt_project.yml", "yaml", "name: pharmacy\nprofile: pharmacy")
    ]


def test_broken_yaml_is_still_indexed_as_text():
    chunks = chunk_yaml("warehouse/x.yml", "models:\n  - name: [unclosed\n")
    assert len(chunks) == 1 and chunks[0].kind == "yaml"


def test_sql_file_is_one_chunk():
    sql = "-- Grain: one row per sale line.\nselect *\nfrom {{ ref('stg_sale_line') }}\n"
    (chunk,) = chunk_sql("warehouse/models/fct.sql", sql)
    assert (chunk.id, chunk.kind, chunk.anchor) == ("warehouse/models/fct.sql", "sql", "")
    assert (chunk.start_line, chunk.end_line) == (1, 3)
    assert chunk.text.startswith("-- Grain")


def test_empty_file_gives_no_chunk():
    assert chunk_sql("a.sql", "\n\n") == []
    assert chunk_markdown("a.md", "") == []


def test_split_long_breaks_on_blank_lines_first():
    lines = ["aaaa", "aaaa", "", "bbbb", "bbbb", "", "cccc"]
    assert split_long(lines, 12) == [(0, 3), (3, 6), (6, 7)]
    assert split_long(lines, 100) == [(0, 7)]


def test_split_long_breaks_a_long_block_on_lines_and_never_inside_a_line():
    lines = ["x" * 10, "y" * 10, "z" * 10]
    assert split_long(lines, 25) == [(0, 2), (2, 3)]
    assert split_long(["x" * 50], 10) == [(0, 1)]


def test_long_section_becomes_numbered_parts_that_cover_it():
    paragraphs = [f"Paragraph {n} " + "word " * 30 for n in range(6)]
    text = "## Long\n\n" + "\n\n".join(paragraphs) + "\n"
    chunks = chunk_markdown("docs/long.md", text, max_chars=400)
    assert len(chunks) > 1
    assert [c.id for c in chunks] == [f"docs/long.md#long~{n}" for n in range(1, len(chunks) + 1)]
    assert all(c.parts == len(chunks) and c.anchor == "long" for c in chunks)
    assert chunks[1].context == f"docs/long.md › Long (part 2 of {len(chunks)})"
    assert all(len(c.text) <= 400 for c in chunks)
    lines = text.split("\n")
    for chunk in chunks:
        assert chunk.text == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
    for paragraph in paragraphs:
        assert sum(paragraph.strip() in c.text for c in chunks) == 1


def test_chunk_file_picks_by_extension():
    assert chunk_file("a.md", "# T\n\nx\n")[0].kind == "markdown"
    assert chunk_file("a.SQL", "select 1\n")[0].kind == "sql"
    assert chunk_file("a.yaml", "a: 1\n")[0].kind == "yaml"
