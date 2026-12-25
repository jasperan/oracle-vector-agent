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

/** Describe a tool call to the engine; undefined when it has no text to shape. */
function describe(e, r) {
  // The tool's arguments are fields of the event itself.
  const base = { tool_call_id: e.tool_use_id }
  if (e.tool === 'Bash') {
    const text = r.isError ? r.text : [r.result?.stdout, r.result?.stderr].filter(Boolean).join('\n')
    return { ...base, tool: 'bash', text, command: e.command, purpose: e.description }
  }
  if (r.isError) return undefined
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
  if (e.tool === 'Read') {
    // Claude Code numbers whatever a read returns, counting from startLine.
    const note = '[Condensed. Ignore the first number on each line; file line numbers follow it.]\n'
    const content = note + text
    const file = { ...r.result.file, content, startLine: 1, numLines: content.split('\n').length }
    return { ...r, result: { ...r.result, file } }
  }
  return { ...r, result: { ...r.result, content: text, numLines: text.split('\n').length } }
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

  on('tool.call', { tool: ['Bash', 'Read', 'Grep'] }, async ($, e, next) => {
    const r = await next(e)
    const input = describe(e, r)
    if (typeof input?.text !== 'string') return r
    // A short read matters once something was cut: it may show the omitted lines.
    if (input.text.length < 800 && !CHECK.test(input.command ?? '') && !(cut && (e.tool === 'Read' || READER.test(input.command ?? '')))) return r
    try {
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
