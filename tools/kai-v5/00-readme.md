# Kai V5 on Windows with WSL2

Kai can search a private Life mirror when its source Mac is asleep. This directory contains the optional runtime and relay. A checkout alone does not enable either one.

## How a query works

1. The Mac builds the [Life recall index](../recall/00-readme.md). The relay sends an SQLite backup, alias scope and reviewed scene vectors over SSH. It separately copies supported images from WeChat assets and diary paintings. The existing text mirror still supplies the original messages, their JSON metadata and diary files.
2. WSL checks the transfer hashes, database integrity, embedding revision, vector coverage and scene vocabulary before replacing the snapshot under a reader lock. The previous files stay in `previous/`. A rejected transfer leaves the active snapshot in use.
3. A private chat can ask the WSL CLI for additional evidence alongside OpenClaw's `memory_search`. It computes the query embedding locally and reranks candidates. Chinese queries also use lexical recall. The reader follows the returned paths to verify dates, participants and source text. A possible delayed reply remains a hypothesis.
4. Scene search covers only reviewed tags. More images may be available by path. Use the image viewer to check visual details. An optional local Takeout archive supports exact-name recovery with size and SHA-256 checks before exposing a file.

Only retrieval runs offline. Chat tools may pass excerpts or images to the configured provider. Restrict these tools to the owner's private conversations. The Unix socket limits local access to the account, but cannot distinguish private and group messages within the same account.

## Deployment layout

Use a private directory outside Git on each machine. Run these commands from the checkout on the appropriate host. Start with a new directory or inspect existing files before updating them.

### Windows host

Use WSL2 with systemd user services, Python 3.10+, NumPy, PyTorch and Transformers with Qwen3 support. The tested environment used PyTorch 2.10 and Transformers 4.57.6 with CUDA. Adjust the Python executable in the private service copy and the relay command together if the environment lives elsewhere.

```sh
umask 077
base="$HOME/.local/share/kai-v5"
mkdir -p "$base"/{models,payload,incoming,tests} "$HOME/.config/systemd/user" "$HOME/.local/bin"
cp tools/kai-v5/{cli.py,daemon.py,native.py,publish.py,runtime.py,takeout.py,switch,kai-v5.service} "$base/"
cp tools/recall/{qwen_recall,recall_pilot,recall_scene}.py "$base/"
chmod 700 "$base"/{cli.py,switch}
ln -s "$base/kai-v5.service" "$HOME/.config/systemd/user/kai-v5.service"
ln -s "$base/cli.py" "$HOME/.local/bin/kai-v5"
systemctl --user daemon-reload
```

- The existing read-only mirror must expose `~/.life-sync-staging/` at `~/.openclaw/workspace/life/`. Check the bind mount and its read-only flag before connecting Kai. The separate text sync must preserve the relay's images.
- Supply matching local model folders under `models/` named `Qwen3-Embedding-4B` and `Qwen3-Reranker-0.6B`, including tokenizer files and revision markers. Compare file hashes against the producer. The runtime never downloads weights.
- Optional `archive.json` holds an absolute WSL ZIP path in `archive` and a single folder name in `directory` under the mirror's `journal/ai-conversations/`. The latter must contain `archive-index.json`. Recovered files remain in the private `verified/` directory.

### Mac host

```sh
umask 077
base="$HOME/.local/share/kai-v5"
mkdir -p "$base"
cp tools/kai-v5/relay.{py,mjs} "$base/"
```

Set the private file `$base/private.json` to a JSON object with a single `host` key holding a trusted SSH alias. Confirm the recipient and permission to copy the private corpus and images. The sibling `life-recall-4b/` must contain `profile.json` with the vault root, `index.sqlite`, `pilot-v5/scope.json` and `pilot-v5/scenes.npz`. Once ready, create `$base/sync-on` and run `node "$base/relay.mjs"`. Check `sync-status.json` and verify the received files. A private LaunchAgent can run that command every 300 seconds with access to the vault.

The relay does not rebuild indexes, install models or propagate image deletions. A current status describes the last published inputs, not the freshness of every source. Remove the local sync marker to pause future transfers. When changing recipients, use a new private relay directory or reset its publication marker after checking the destination.

## Verify and enable

Freeze private queries, required source IDs, date cutoffs and quality thresholds before testing. On WSL run the private evaluation against `runtime.request(query, cut, k)` from the deployment directory before opening the CLI. Keep all fixtures and receipts outside Git. Record the weight checks in `tests/weights-ok`, media verification in `tests/media.json`, and diary and image scores in `tests/diary.json` and `tests/scene.json`. Write `tests/accepted` only after reviewing the results. The switch checks for nonempty receipts, it does not grade them. Revalidate after changing models or code.

```sh
cd "$HOME/.local/share/kai-v5"
./switch on
./cli.py status
./cli.py search 'example query' -k 5 --summary
./switch off
```

Verify native search still works when disabled. Re-enable with `./switch on`. In the host-local agent instructions, use `~/.local/bin/kai-v5 search` alongside native search for the owner's private history. Pass the query as one safely quoted argument. Use `--before YYYY-MM-DD` for an inclusive cutoff. Use native search for recent sessions and whenever the snapshot is stale or unavailable. Never assume the shape of a tool response. Keep the fallback available even when another call fails. For explicit recovery requests use `kai-v5 takeout` with the exact basename.

Test independence with a detached WSL job that exercises both retrieval paths and reads a synthetic image. Check that its start and finish fall inside actual Mac sleep and that the mirror timestamp stayed fixed. The deployment passed this check. A disconnected shell alone does not establish lid-closed operation.

## Measurement and rollback

A private acceptance run found all required sources in 12 of 12 diary cases and placed the target image in the top five for 16 of 16 scene queries, first for 14. All three Windows layouts passed the same cases. These small samples describe one installation.

| BF16 layout on an 8 GiB laptop GPU | Peak PyTorch allocation | Median warm query |
| --- | ---: | ---: |
| 22 embedding layers on GPU, reranker resident | 5,469 MiB | 1.04 s |
| Unload and reload between models | 4,280 MiB | 3.42 s |
| 15 embedding layers on GPU, reranker resident | 4,111 MiB | 1.17 s |

The same cached workflow on the Mac took 5.82 s. Measurements exclude chat generation and use six warm queries after one cold query. The selected service caps GPU embedding layers at 15 and releases memory after 150 idle seconds. A cold service query took about 12 seconds. Driver and desktop memory are additional.

Run `~/.local/share/kai-v5/switch off` on WSL to stop the service and return to native search. Pause the Mac relay separately. Neither step deletes the local mirror or the archive.
