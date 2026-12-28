# What gets shortened, and how

The [ranker](PLUGIN-ORACLE.md) picks lines by what you asked. Before it runs, the engine looks at what kind of output it has, because much of it can be shortened without any judgment: a table with thirty rows does not need its column names thirty times.

Three rules hold for all of it:

1. **The original is stored first.** If that fails, the agent gets the original.
2. **Every cut says where the rest is.** A marker names the lines of the stored original, and the agent reads them like a file.
3. **What the next call needs stays whole.** Numbers, IDs, paths, file names, and element references are never cut in the middle.

The kind is found by looking at the output, not at the command. In my own sessions two thirds of all terminal output came from chained commands, such as `cd api && npm ci && npm test`, where a rule for `npm` would not know what it is looking at.

## Terminal

| Output | What the agent reads |
| --- | --- |
| Installs, builds, image pulls: apt, apk, pip, uv, npm, cargo, go, Maven, Docker, Terraform, `git clone` | Everything but the routine lines, such as `Downloading …` and `Compiling …`. The marker counts them. The line about a package you named stays. |
| Failed CI runs (`gh run view --log`) | Each job and step once, as a heading, and not on every line |
| `git log`, `git diff --stat`, `docker ps`, `kubectl get` | A table with every row, if it fits |
| Python tracebacks | The last line, which is the cause, always stays |
| Tests, logs, everything else | [As before](PLUGIN-ORACLE.md) |

```text
… [lines 63-112 omitted: 40 downloads, 10 unpacked packages]
#7 6.432 Fetched 64.3 MB in 0s (175 MB/s)
… [lines 114-358 omitted: 243 unpacked packages, 1 layer step]
#8 [4/7] COPY requirements.txt .
```

This is from a `docker build` that fails in step 6: 25,238 characters before and 2,553 after, with the traceback whole.

## JSON and MCP servers

- **Lists become tables.** What every row shares is said once, empty columns are left out, and nested objects are named by their title or name.
- **Columns follow the question.** Ask which releases were yanked, and `yanked` is a column and the yanked ones are shown first.
- **Objects are opened where the question points.** The rest is folded to one line with its line numbers.
- **Envelopes are opened.** Many servers send `{"content": "…"}` with every line break escaped. The engine reads the text inside as what it is, such as Python source.
- **Links and encoded files.** Of a dozen API links per object, the page for people stays. A picture as Base64 becomes `[image/png data, 58 KB]`.
- **Web pages** (Playwright accessibility snapshots) lose their empty containers. Every link, button and field keeps its reference, so the agent can still click it.

Thirty GitHub issues from `list_issues`, 161,369 characters, become 8,835: each issue with its number, title, author, labels, dates, and the start of its text.

## Files

| File | Without | With |
| --- | --- | --- |
| PDF | Claude Code sends each page as text and as a picture | the text of the pages |
| Word, PowerPoint, Excel | most agents cannot read them | headings, paragraphs, tables, slides, sheets |
| Notebooks | JSON, or all cells | cells by number, with the text of their output; pictures are named |
| Screenshots, in Claude Code and pi | up to 4,784 tokens on recent Claude models | 1,560, if every letter stays readable |
| Source and documents | | outline and passages, [as before](PLUGIN-ORACLE.md) |

Scanned PDFs, ranges of pages, and damaged files are left as they are. So is a short notebook in Claude Code, which shows its pictures.

### Pictures

Recent Claude models take pictures of up to 2,576 pixels and charge by area. Most screenshots from a high-density display are readable at 1,568 pixels, for a third of the tokens. Some are not, and an agent that misreads a number costs more than it saves.

So the engine tries it. It shrinks the picture, enlarges it again, and measures how much fine detail is gone. Above 15%, the original goes through. On 40 screenshots of 8 pages in 5 window sizes, text recognition read the ones that pass as well as before. Dense pages with small letters lost half of their text or more; those are the ones it refuses. In one of those, Claude read 6 numbers wrong at the smaller size and none at the full size.

It does nothing for models that charge a flat price for a picture, for older Claude models, and in omp, which already sends 1,568 pixels. Screenshots from MCP tools are left alone, because the agent uses their coordinates to click.

## Does the answer survive?

A small result is easy to make. What matters is whether the answer is still in it.

For 49 real outputs of public commands, APIs, and MCP servers, an agent that did not know how the filters work read the raw text, and wrote down a question and the 4 to 6 facts that its answer needs. The filters were developed on 35 of them. The other 14 were captured afterwards and scored once:

| 14 held-out outputs, 1.5 million characters | Facts kept | Size |
| --- | ---: | ---: |
| These filters | **83%** | 5.9% |
| Version 0.4.0, without them | 54% | 2.9% |
| The first and last lines, same size as the filters | 27% | 5.9% |

The filters often show more than the version before, which cut lists down to a few rows. What is missing is one read away, but the agent has to know that it needs it.

```bash
cd python && uv run python ../benchmark/filters/run.py --misses          # no database needed
```

[Every capture, question, fact and result](../benchmark/filters).

## How much of your work this is

It depends on what your agents read, so look before you expect anything. In 45 days of my own omp sessions:

- **Terminal filters: almost nothing.** Of 9,000 outputs of commands, they changed 14. I rarely install or build through an agent, and tests and logs were already covered.
- **MCP servers: nothing.** I hardly use them. If you work with the GitHub or Playwright server, this is where the large results are.
- **Pictures: nothing in omp,** which already shrinks them, although pictures were 30% of what my agents read.

`ova stats` shows what each filter saved for you.

## What I left out

- **Your own filter rules in a config file.** They would need upkeep, and the ranker handles output it has never seen.
- **Leaving out what the agent has read before.** Only 4% of my output was a repeat, and after the conversation is compacted the agent no longer has it.
- **Web pages as HTML.** The `.html` files in my sessions were source that the agent was editing.
