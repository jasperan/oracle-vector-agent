# What gets shortened, and how

The [ranker](PLUGIN-ORACLE.md) picks lines by what you asked. Before it runs, the engine looks at what kind of output it has, because much of it can be shortened without any judgment: a table with thirty rows does not need its column names thirty times.

Two rules hold for all of it:

1. **The original is stored first.** If that fails, the agent gets the original.
2. **Every cut says where the rest is.** A marker names the lines of the stored original, and the agent reads them like a file. Columns and fields that are left out or empty are listed by name, up to twenty.

The kind is found by looking at the output, not at the command. In my own sessions two thirds of all terminal output came from chained commands, such as `cd api && npm ci && npm test`, where a rule for `npm` would not know what it is looking at.

## Terminal

| Output | What the agent reads |
| --- | --- |
| Installs, builds, image pulls: apt, pip, uv, npm, cargo, go, Maven, Docker, Terraform, `git clone` | Everything but the routine lines, such as `Downloading …` and `Compiling …`. The marker counts them. |
| Failed CI runs (`gh run view --log`) | Each job and step once, as a heading with its start and end time |
| `git log`, `git diff --stat`, `docker ps`, `kubectl get` | A table with every row, if it fits |
| Python tracebacks | The last line, which is the cause, goes first when space is short |
| Tests, logs, everything else | [As before](PLUGIN-ORACLE.md) |

A line that starts like a routine one but reports a problem stays: `checking for OpenSSL... no`, a skipped test task, a deprecated package with a vulnerability, a progress bar with `loss=nan`. So does the last line about a package that you name, unless more than twelve lines mention it.

```text
… [lines 63-112 omitted: 40 downloads, 9 container notes, 1 unpacked package]
#7 6.432 Fetched 64.3 MB in 0s (175 MB/s)
… [lines 114-358 omitted: 225 unpacked packages, 18 container notes, 1 layer step]
#8 [4/7] COPY requirements.txt .
```

This is from a `docker build` that fails in step 6: 25,238 characters before and 2,586 after, with the traceback whole.

## JSON and MCP servers

- **Lists become tables.** What every row shares is said once, empty columns are left out, and nested objects are shown by name, with their state: `test (conclusion: failure)`. Lists of times and values that belong together become one table.
- **Columns follow the question.** Ask which releases were yanked, and `yanked` is a column, and the yanked ones are among the rows that stay.
- **Objects are opened where the question points.** The rest is folded to one line with its line numbers.
- **Envelopes are opened.** Many servers send `{"content": "…"}` with every line break escaped. The engine reads the text inside as what it is, such as Python source. What else came with it, such as a warning or the link to the next page, is below the text.
- **Said twice, read once.** omp prints the result of an MCP tool as text and again as JSON.
- **Links and encoded files.** Of a dozen API links per object, one stays, the page for people if there is one. A picture as Base64 becomes `[image/png data, 58 KB]`.
- **Web pages** (Playwright accessibility snapshots) lose their empty containers. Up to 14,000 characters, every link, button and field keeps the reference that a click needs. On a longer page the agent gets the parts that fit the question, and the lines of the others.

IDs, paths, file names and hashes in a table are whole up to 200 characters, or their column is left out.

Thirty GitHub issues from `list_issues`, 161,369 characters, become 8,944: each issue with its number, title, author, labels, dates, and the start of its text.

## Files

| File | Without | With |
| --- | --- | --- |
| PDF | Claude Code sends each page as text and as a picture | the text of the pages |
| Word, PowerPoint, Excel | most agents cannot read them | headings, paragraphs, tables, footnotes; slides in order with their notes; sheets with their dates, hours and percentages |
| Notebooks | JSON, or all cells | cells by number, with the text of their output; pictures are named |
| Screenshots, in Claude Code and pi | up to 4,784 tokens on recent Claude models | 1,560, if the letters stay readable |
| Source and documents | | outline and passages, [as before](PLUGIN-ORACLE.md) |

The first line of a document says what is not in it, such as pictures, charts, comments, or formulas. Scanned PDFs, ranges of pages, damaged files, and Office files that unpack to more than 40 MB are left as they are. So is a short notebook in Claude Code, which shows its pictures.

### Pictures

Recent Claude models take pictures of up to 2,576 pixels and charge by area. Many screenshots from a high-density display are readable at 1,568 pixels, for a third of the tokens. Some are not, and an agent that misreads a number costs more than it saves.

So the engine tries it. It shrinks the picture, enlarges it again, and measures how much fine detail is gone. Above 15%, the original goes through. I checked the limit on 40 screenshots of 8 pages in 5 window sizes: text recognition read the ones that pass as well as before. Dense pages with small letters lost up to two thirds of their words, and those are refused. In the hardest one, Claude read 6 numbers wrong at the smaller size and none at the full size.

It does nothing for models that charge a flat price for a picture, for older Claude models, and in omp, which already sends 1,568 pixels. Screenshots from MCP tools are left alone, because the agent uses their coordinates to click.

## Does the answer survive?

A small result is easy to make. What matters is whether the answer is still in it.

For 49 real outputs of public commands, APIs, and MCP servers, an agent that did not know how the filters work read the raw text, and wrote down a question and the 4 to 6 facts that its answer needs. The filters were developed on 35 of them. The other 14 were captured afterwards, and nothing was tuned to them:

| 14 held-out outputs, 1.5 million characters | Facts kept | Size |
| --- | ---: | ---: |
| These filters | **82%** | 5.9% |
| Version 0.4.0, without them | 54% | 2.9% |
| Lines that share the most words with the question, same size as the filters | 52% | 5.9% |
| The first and last characters, same size as the filters | 27% | 5.9% |

- **They show more than the version before,** twice as much here, which cut lists down to a few rows. Part of the gain comes from that.
- **They are not better everywhere.** On 8 of the 49, version 0.4.0 kept more facts. Three times it had left the whole result as it was. The clearest loss is a source file of 180,173 characters, where the outline shows the method that the question is about but not its body: 1 of 5 facts.
- **A fact is a string that has to be there.** Whether an agent finds it is another question. What is missing is one read away, but the agent has to know that it needs it.

```bash
cd python && uv run python ../benchmark/filters/run.py --misses          # no database needed; 82% without the ranking model
```

[Every capture, question, fact and result](../benchmark/filters). E-mail addresses in the captures were replaced.

## How much of your work this is

It depends on what your agents read, so look before you expect anything. In 45 days of my own omp sessions:

- **Terminal filters: almost nothing.** Of 9,000 outputs of commands, they changed 17. I rarely install or build through an agent, and tests and logs were already covered.
- **MCP servers: nothing.** I hardly use them. If you work with the GitHub or Playwright server, this is where the large results are.
- **Pictures: nothing in omp,** which already shrinks them, although pictures were 30% of what my agents read.

`ova stats` shows what each filter saved for you.

## What I left out

- **Your own filter rules in a config file.** They would need upkeep, and the ranker handles output it has never seen.
- **Leaving out what the agent has read before.** Only 4% of my output was a repeat, and after the conversation is compacted the agent no longer has it.
- **Web pages as HTML.** The `.html` files in my sessions were source that the agent was editing.
