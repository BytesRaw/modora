// SPDX-License-Identifier: Apache-2.0
/** Questions to the server that wait for each other (ARCHITECTURE §8). What a change brings with
 * it depends on what the changes before it brought: asked side by side, a slow answer would undo
 * what a later one said. */
export class Turns {
  private last: Promise<unknown> | null = null;
  private readonly newest = new Map<string, object>();

  /** Runs `question` once those before it are answered; at once when there is none. A question
   * about `name` that still waits when a newer one about it comes is not asked. */
  ask(name: string, question: () => Promise<void>): Promise<void> {
    const turn = {};
    this.newest.set(name, turn);
    const run = async () => {
      if (this.newest.get(name) === turn) await question();
    };
    const work = this.last ? this.last.then(run) : run();
    const last: Promise<unknown> = work
      .catch(() => undefined)
      .then(() => {
        if (this.last === last) this.last = null;
      });
    this.last = last;
    return work;
  }
}
