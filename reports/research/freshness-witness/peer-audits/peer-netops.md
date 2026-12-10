# NetOps Copilot 0.2.0 @ bd7337c — subagent source audit (read-only), 2026-12-09
C=src/netops_copilot/changes.py, T=tests/test_journal_keyed.py, A=agmi adapter netops_copilot_journal.py

1. Unkeyed journal (VERIFIED). append() C:197-211 {seq,time,fields,prev,hash}; hash=SHA-256(json.dumps(sort_keys)) over all but hash (C:205,46-47). verify_journal() C:219-225 audit-only; journal() C:182-187 does not check chain; rollback() C:516 reads unchecked journal.
2. Keyed anchor (VERIFIED). Enabled by NETOPS_JOURNAL_KEY_FILE + NETOPS_JOURNAL_ANCHOR_DIR (C:85-89). Key = file bytes >=32 (C:113-120). MAC=HMAC-SHA256 over {"store":store_id,**body} (C:122-124); store_id=SHA-256(resolved state dir path) (C:104-107). Entries add alg,epoch (C:201-203). Anchor <anchor_dir>/<store_id[:32]>.json={epoch,seq,head,mac} (C:110-111,136-141). _keyed_problem() C:143-167: alg, seq, entry.epoch==anchor.epoch, prev, HMAC, head==anchor or exactly one ahead (C:162-165). T9: journal shorter than anchor -> C:166. T10: reset() C:241-246 reads epoch, rmtree, writes anchor {epoch+1,0,GENESIS}; restored copy carries epoch N vs anchor N+1 -> C:153-154.
3. Write ordering (VERIFIED; consequences INFERRED). Append: verify -> open("a") write line (no fsync) -> _write_anchor (tmp write_text, no fsync, os.replace) C:206-210,139-141. Crash between line and anchor tolerated by one-ahead rule (C:160-161, T:181-187). Partial line -> raw ValueError (C:180). Reset crash after rmtree before anchor write -> refused forever. No repair path.
4. Anchor missing -> treated as fresh {epoch0,seq0,GENESIS} (C:127-129): deleting anchor resets epoch (weak if anchor dir writable, outside stated model). Corrupt JSON -> raw ValueError (C:130); bad MAC -> JournalIntegrityError (C:132-133). Stale anchor (>=2 ahead) refused C:166. Foreign store: store id in HMAC + anchor filename; moving the dir breaks the journal.
5. Concurrency: no locks/CAS (grep none). Concurrent appends -> duplicate seq -> permanent refusal.
6. Key custody: plaintext key file, README:433-438 (secrets.token_hex(32), chmod 600). No key id/rotation.
7. Erasure: only Store.reset() (whole dir); anchor records epoch+1, seq 0 only. No per-entry erasure.
8. Authorized restore: absent; would require copying matching anchor (INFERRED).
9. Offline, stdlib only (C:15-24). Attacker: read/write state dir, not key file or anchor dir (C:68-76, README:430).
