// Oracle Vector Agent mod for Claude Code.
//
// A mod sees every finished tool call, failed ones included, and may replace
// its result. Command hooks cannot: the event for a failed command has no way
// to rewrite the output, and failing tests are the output worth shaping most.

const session = `claude-${crypto.randomUUID()}`
const launcher = 'exec "${ORACLE_VECTOR_AGENT_HOME:-$HOME/.oracle-vector-agent}/bin/oracle-vector-agent" "$0"'
let prompt = ''
let cut = false
// A passing test run is short, yet it is what shows that a failure is gone.
const CHECK =
  /(?:^|[\s;&|/(])(?:pytest|py\.test|unittest|tox|nox|vitest|jest|tsc|vue-tsc|mypy|eslint|ruff\s+check|node\s.*--test|(?:cargo|go|deno|bun|npm|pnpm|yarn|make|just)\s+(?:run\s+)?(?:test|t|check|lint|vet|build|clippy|typecheck|type-check))(?=$|[\s:;&|)-])/

// A program that prints files, somewhere in a shell command.
const READER = /(?:^|[\s;&|(])(?:cat|sed|nl|head|tail|bat|less|more)\s/

const command = (name) => ['sh', '-c', launcher, name]

const DOCUMENT = /\.(?:pdf|docx|pptx|xlsx|ipynb)$/i

/** Whether Claude Code could not show the file, unlike one that is missing or that the user refused. */
function isUnreadable(e, r) {
  const said = (r.text ?? '').replaceAll(e.file_path, '')
  return /cannot read binary|too (?:many|large)|exceeds/i.test(said) && !/permission|denied|refused|not allowed/i.test(said)
}

const NOTEBOOK_CHARS = 6000
const RECALL = 'mcp__oracle-vector-agent__read_artifact'

/** The text of an MCP result, which is a string or a list of blocks. */
function mcpText(result) {
  if (typeof result === 'string') return result
  if (!Array.isArray(result)) return undefined
  const texts = result.filter((block) => block?.type === 'text').map((block) => block.text)
  return texts.length ? texts.join('\n') : undefined
}

/** Describe a tool call to the engine; undefined when it has no text to shape. */
function describe(e, r) {
  // The tool's arguments are fields of the event itself.
  const base = { tool_call_id: e.tool_use_id }
  // Claude Code sends every page of a PDF as text and as a picture, and cannot
  // open Office files. The engine reads both, unless certain pages were asked for.
  if (e.tool === 'Read' && DOCUMENT.test(e.file_path) && !e.pages && (r.isError ? isUnreadable(e, r) : r.result?.type === 'pdf')) {
    return { ...base, tool: 'read', text: '', path: e.file_path }
  }
  // A short notebook is best as Claude Code shows it, with its pictures.
  if (e.tool === 'Read' && r.result?.type === 'notebook') {
    return (r.text?.length ?? 0) < NOTEBOOK_CHARS ? undefined : { ...base, tool: 'read', text: '', path: e.file_path }
  }
  if (e.tool === 'Bash') {
    const text = r.isError ? r.text : [r.result?.stdout, r.result?.stderr].filter(Boolean).join('\n')
    return { ...base, tool: 'bash', text, command: e.command, purpose: e.description }
  }
  if (r.isError) return undefined
  if (e.tool.startsWith('mcp__')) {
    return { ...base, tool: 'mcp', text: mcpText(r.result), command: e.tool, path: typeof e.path === 'string' ? e.path : undefined }
  }
  if (e.tool === 'Read') {
    const file = r.result?.file
    return {
      ...base,
      tool: 'read',
      text: file?.content,
      path: e.file_path,
      first_line: file?.startLine ?? 1,
      ranged: e.offset !== undefined || e.limit !== undefined,
    }
  }
  if (e.tool === 'Grep') return { ...base, tool: 'grep', text: r.result?.content }
  return undefined
}

/** What the agent wrote since the last prompt; it names what it looks for now. */
async function lastSaid($, agentId) {
  try {
    const rows = await $.session.messages(agentId ? { agentId, last: 6 } : { last: 6 })
    for (const row of Array.isArray(rows) ? rows.reverse() : []) {
      if (row.role === 'assistant' && row.text?.trim()) return row.text
      if (row.role === 'user' && !row.toolResults?.length) return ''
    }
  } catch {
    // Older releases cannot read the transcript; the prompt has to do.
  }
  return ''
}

/** Put shaped text where the tool keeps its output. */
function replace(e, r, text) {
  if (e.tool === 'Bash') {
    // Claude Code only accepts a normal result here, so the exit status stays
    // in the text ("Exit code 1") and the error flag is lost.
    return { result: { stdout: text, stderr: '', interrupted: false, isImage: false } }
  }
  if (e.tool.startsWith('mcp__')) {
    if (typeof r.result === 'string') return { ...r, result: text }
    const others = r.result.filter((block) => block?.type !== 'text')
    return { ...r, result: [...others, { type: 'text', text }] }
  }
  if (e.tool === 'Read' && r.result?.type !== 'text') {
    const numLines = text.split('\n').length
    return { result: { type: 'text', file: { filePath: e.file_path, content: text, numLines, startLine: 1, totalLines: numLines } } }
  }
  if (e.tool === 'Read') {
    // Claude Code numbers whatever a read returns, counting from startLine.
    const note = '[Condensed. Ignore the first number on each line; file line numbers follow it.]\n'
    const content = note + text
    const file = { ...r.result.file, content, startLine: 1, numLines: content.split('\n').length }
    return { ...r, result: { ...r.result, file } }
  }
  return { ...r, result: { ...r.result, content: text, numLines: text.split('\n').length } }
}

/** A picture that reads the same in a smaller size costs a third of the tokens. */
async function fitImage($, e, r) {
  const file = r.result.file
  const run = await $.process.run(command('image-json'), {
    stdin: JSON.stringify({
      data: file.base64, path: e.file_path, tool_call_id: e.tool_use_id, session_id: session, model: await $.session.model(),
    }),
  })
  const fitted = JSON.parse(run.stdout)
  if (!fitted) return r
  const dimensions = { ...file.dimensions, displayWidth: fitted.width, displayHeight: fitted.height }
  return { ...r, result: { ...r.result, file: { ...file, base64: fitted.data, type: fitted.mime, dimensions } } }
}

export function register(on) {
  on('session.start', async ($, e, next) => {
    await $.tool.register({
      name: 'read_artifact',
      description:
        'Read lines that oracle-vector-agent omitted from an earlier tool result. ' +
        'Pass the reference from that result with a narrow line range, such as "local://000101.log:9-80".',
      inputSchema: {
        type: 'object',
        properties: { ref: { type: 'string', description: 'local://<id>.log:START-END' } },
        required: ['ref'],
      },
      isDeferred: false,
    })
    try {
      await $.process.run(command('warm'))
    } catch {
      // Not installed yet: every tool result then stays as it is.
    }
    return next(e)
  })

  on('tool.run', { tool: 'mcp__oracle-vector-agent__read_artifact' }, async ($, e) => {
    const run = await $.process.run(command('expand-json'), { stdin: JSON.stringify({ ref: e.ref }) })
    if (run.exitCode !== 0) return { result: `oracle-vector-agent is unavailable: ${run.stderr.trim()}`, isError: true }
    const answer = JSON.parse(run.stdout)
    return { result: answer.content[0].text, isError: answer.isError }
  })

  on('prompt.submit', async ($, e, next) => {
    prompt = e.text
    return next(e)
  })

  on('tool.call', {}, async ($, e, next) => {
    const r = await next(e)
    if (e.tool === RECALL) return r
    if (e.tool === 'Read' && r.result?.type === 'image') {
      try {
        return await fitImage($, e, r)
      } catch {
        return r
      }
    }
    try {
      const input = describe(e, r)
      if (typeof input?.text !== 'string') return r
      const opened = input.tool === 'read' && DOCUMENT.test(input.path)
      // A short read matters once something was cut: it may show the omitted lines.
      if (!opened && input.text.length < 800 && !CHECK.test(input.command ?? '') && !(cut && (e.tool === 'Read' || READER.test(input.command ?? '')))) return r
      const [said, cwd] = await Promise.all([lastSaid($, e.agentId), $.session.cwd()])
      const run = await $.process.run(command('shape-json'), {
        // The engine has one token size for every Claude model.
        stdin: JSON.stringify({ input: { ...input, cwd }, session_id: session, intent: prompt, said, model: 'claude' }),
      })
      const { text } = JSON.parse(run.stdout)
      if (text === null) return r
      cut = true
      return replace(e, r, text)
    } catch {
      return r
    }
  })
}
