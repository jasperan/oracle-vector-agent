/**
 * Oracle Vector Agent hooks for Capy.
 *
 * A Capy hook cannot replace the result of a tool, but it can change a command
 * before it runs. So `bash` commands run through `oracle-vector-agent run`,
 * which prints their output shaped. On a machine without Oracle Vector Agent,
 * commands stay as they are.
 *
 * Capy reads the declarations without running this file: keep them literal.
 */

import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { definePlugin } from "@capy/plugin-sdk";

const LAUNCHER = join(process.env.ORACLE_VECTOR_AGENT_HOME || join(homedir(), ".oracle-vector-agent"), "bin", "oracle-vector-agent");
// These change the shell itself, which a command that runs in its own shell cannot do.
const CHANGES_SHELL = /(?:^|[\s;&|(])(?:export|source|\.|alias|unalias|unset|set|shopt|exec|ulimit|umask|trap|nohup|disown)(?=\s)|(?:^|[;&\n])\s*\w+=\S*\s*(?:$|[;&\n])/;
// The agent reads omitted lines with it; those must arrive whole.
const RECALLS = /\bbin\/oracle-vector-agent'?\s/;
// Linux takes at most 128 KB in one argument.
const MAX_COMMAND = 100_000;

const quoted = (text: string) => `'${text.replaceAll("'", `'\\''`)}'`;

export default definePlugin({
  name: "oracle-vector-agent",
  hooks: {
    userPrompt: [
      {
        id: "remember-request",
        description: "Keep your request on this machine, to rank command output by it",
        async run(event, ctx) {
          if (!existsSync(LAUNCHER)) return;
          await ctx.exec(LAUNCHER, ["intent-json"], {
            input: JSON.stringify({ session_id: ctx.rootThreadId, prompt: event.text }),
          });
        },
      },
    ],
    beforeTool: [
      {
        id: "shape-command-output",
        description: "Run bash commands through oracle-vector-agent, which shortens long output",
        match: ["bash"],
        run(event, ctx) {
          const command = event.input.command;
          if (!existsSync(LAUNCHER) || command.length > MAX_COMMAND) return;
          if (CHANGES_SHELL.test(command) || RECALLS.test(command)) return;
          const run = `${quoted(LAUNCHER)} run --session ${quoted(ctx.rootThreadId)} --pwd "$ova_pwd" -- ${quoted(command)}`;
          // Follow the command to the directory it ended in, and keep its exit code.
          const after = `ova_code=$?; cd "$(cat "$ova_pwd")"; rm -f "$ova_pwd"; (exit $ova_code)`;
          return { input: { command: `ova_pwd=$(mktemp); ${run}; ${after}` } };
        },
      },
    ],
  },
});
