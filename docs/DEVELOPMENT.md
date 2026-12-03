# Development workflow

## Roles

- The coordinator defines work packets in `docs/CONTRACTS.md`. Packet signatures are fixed once written; change them only by agreement with the coordinator.
- Each packet is built by one contributor on its own branch, named after the packet, for example `m0-a-container`.

## Packet flow

1. Start the branch from the current `main`.
2. Write the code and its tests together. A packet is not done until its acceptance tests pass.
3. Open the branch for review. The reviewer reads the diff against the contracts.
4. Run the full test suite (`pytest`) on the branch, with `WOH2_FIXTURES` set to the real save copies.
5. Merge to `main` only after review and a green full run.

## Commits

- Keep each commit to one logical change with a clear subject line.
- End every commit message with a `Co-Authored-By` trailer for the agent that wrote the change, for example `Co-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>`.

## Milestone gates

A milestone is complete only when its gate is checked in the game, not only in tests.

- M0: unchanged saves rebuild byte for byte. Every fixture save, parsed and written back with no edits, must match the original file.
- M1: herd icons line up with the in-game map. The editor's map positions must match where the herds stand in the game.
- M2: an edited save loads in the game and survives the game's own re-save. The game must load the edit, and its next save must keep the change.
- M3: herd sizes hold after in-game days. Herd counts must stay the same after the game has run for several in-game days.

## Test data

- Real saves stay outside git. Set `WOH2_FIXTURES` to a local folder of copies.
- Never commit `.nrgs` files or anything derived from them that contains save data.
