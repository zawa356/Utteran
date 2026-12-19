# D1-B C: stage子プロセス監督・終了証明（限定先行実装、#99/#112/#55）

> 2026-12-18 夜間独立タスクC。基点 `codex/d1b-nightly-base-20261218`（指示書コミット `e78ed7e`、seed `91ed6a3`）、
> 版据置 0.1.81。**既定B3/CLI/GUIに実adapterを接続しない。B3 gate（`run_stage` はB3 profile worker内で拒否）は外さない。**
> 指示書: `docs/development/2026-12-18-nightly/03-d1b-supervision.md`。#55を完了扱いにしない。

## 1. 何が問題だったか

D1-AではPOSIXのstage子が新session（`start_new_session`）だった。B3の外側所有者 `worker_client` は
workerのprocess groupをSIGKILLして空を証明するが、stageのsession/groupはその外にある。さらに、子が
native推論でGILを握ったまま戻らないと、子の制御threadがrequest pipeのEOFを見て自分のgroupを止める
自己回収（runner）は走らない。結果として、workerが強制終了されると stage子と孫が誰にも止められず残り、
`worker_client` のgroup証明はそれでも「空」と答える。合成ハーネスでこの状態を実際に再現した（§6の対照試験）。

## 2. 採用した方式（Linux）: workerのPOSIX sessionを境界にする

- **境界の確定時期**: `worker_client` は既にworkerを `start_new_session` で起動している（sid = worker PID）。
  sessionはforkで継承され、子は `setsid()` しない限り抜けられない。境界はworkerがコードを1行も実行する前に
  外側所有者が作ったもので、**登録手順も登録前の逃げ窓も存在しない**。stageがnative推論/孫起動できる前から
  回収対象は「このsessionの全member」として確定している。
- **launcher（内側所有者）**: stage子を `process_group=0`（自分のgroupの長、**同じsession**）で起動する。
  launcherは従来どおり自分のgroupを停止・証明する（`_posix_group_gone`）。新sessionは作らない。
- **runner**: EOF時の自己回収は「launcherが作ったgroupの長（sessionの長ではない）」だけが行う。
  `runner.main()` からのみ有効（`serve(..., reclaim_group=True)`）。**終了証拠には使わない**（GIL保持時は走らない）。
- **外側所有者**: `utteran_gui.processes.end_posix_session(leader)`。workerのgroupを止めた後に呼ぶ。
  1. `/proc` を全走査し、`session == leader` かつ zombie(Z/X)でないものをmemberとする。
  2. memberから親子関係（ppid）を辿り、session外の生存子孫（`setsid()` 脱出で親がまだ生きているもの）を見つける。
     見つけたら停止対象に加え、**結果は証明なし（False）**にする。
  3. 各対象を `pidfd_open` で固定し、`/proc/<pid>/stat` を読み直して開始時刻（starttime）が観測時と同じときだけ
     `pidfd_send_signal(SIGKILL)` する。開始時刻が違えば観測したprocessは既に消えており、PIDの新しい持ち主には
     触れない（PID再利用での誤停止を防ぐ）。生存中はPIDが再利用されないので、一致は同一processを意味する。
  4. 生存memberも脱出子孫もいない走査が得られ、**かつその走査が静止していた**ときだけ True。期限内に得られなければ False。
     `/proc` の走査は原子的なsnapshotではない。memberが走査位置より後ろ（PIDの折返し等）に子をforkし、自分の項目が
     読まれる前に終了すると、1回の走査が生存memberを見落とす。sessionはforkでしか増えず（既存sessionへの参加は不可）、
     forkは必ずPIDを割り当てるため、走査の前後で名前空間の「最後に割り当てたPID」（`/proc/loadavg` 第5欄、入れ子の
     PID名前空間でのforkも親名前空間でPIDを割り当てる）が同じなら、走査中に新しいprocessは作られておらず、走査終了時に
     生きているprocessは走査中ずっと生きていて列挙されている。値が変わった走査は空でも証明に使わず再走査する。
     他processのfork・thread生成が続いて静止しない環境では期限まで再走査し False（不確実時は拒否）。`/proc/loadavg`
     が読めなければ False。pidfdは「観測したPIDを安全に止める」ためのもので、未観測memberの不在証明ではない。
- **sidは偽装できない**: Linuxはsession ID（=struct pid）をmemberが1つでも生きている（zombie含む）間は解放しない。
  「生存memberなし」はPID再利用で偽れない。自己申告（PID/PGIDの申告、PIDファイル、`kill(pid,0)`、子threadの生存）は
  一切使わない。
- **B3への非有効化接続**: `WorkerClient(..., prove_session=False)`（既定off、製品コードで有効化する呼出しはない。
  試験で静的に確認）。onのときだけ `_cleanup` でgroup停止の後に `end_posix_session` を呼び、Falseなら
  `cleanup_failed("session_exit_unproven", descendants=True)` → 既存の `child_exit_unconfirmed` /
  `descendants_unverified` → recovery_required、heavy slotは開放しない。Windowsでは呼ばない（Job Objectが担う）。

### 順序

```
GUI worker_client (外側所有者, 生存)          B3 worker (session長, sid=W)        stage子 (group長 S, session W)    孫
  Popen(start_new_session) ───────────────► [session W 確定]
                                              run_stage: Popen(process_group=0) ─► [group S, session W]
                                                                                    native推論(GIL保持) ──fork──► [group S, session W]
  … workerが無応答 / timeout / 強制終了 …
  killpg(W, SIGKILL), wait  ──────────────► ×
  (従来のgroup証明: Wのgroupは空 = 真だが不十分)
  end_posix_session(W):
    /proc走査 → session W の生存 = {S, 孫}
    pidfd固定 + starttime照合 → SIGKILL ─────────────────────────────────────────► ×                              ×
    再走査 → 生存なし・脱出なし → True
  (False → session_exit_unproven → recovery_required, slot保持)
```

Windows（変更なし、試験を追加）:

```
GUI ProcessSupervisor: kill-on-close Job O（GUIだけがhandle保持）
  └ B3 worker ∈ O
      └ run_stage: CREATE_SUSPENDED → Job S（workerだけがhandle保持、Oにnest）へ割当 → resume
          └ venv redirector ∈ S⊂O → 実interpreter ∈ S⊂O → 孫 ∈ S⊂O
worker強制終了 → OSがSのhandleを閉じる → kill-on-closeでSの全員終了（非同期）
外側の証明: TerminateJobObject(O) → ActiveProcesses(O)==0（nestしたSのmemberもOのmemberとして数えられる）
breakaway: どちらのJobにもBREAKAWAY_OK/SILENT_BREAKAWAY_OKを付けない。入れ子Jobでは外側（例: CIランナーのJob）がbreakawayを許すとCreateProcess自体は成功することがあるため、証明の根拠は「拒否されること」ではなく「CREATE_BREAKAWAY_FROM_JOBで起動した子もstage Jobのmemberに残り、stage Jobとともに終了すること」とする（Windows CIで確認）
handle閉鎖順: 正常時は launcher が S を terminate→ActiveProcesses==0→close、その後 worker終了、GUIがOをterminate→0→close。
```

## 3. 証拠の型と責務

| 証拠 | 誰が | 何を証明するか | 使わないもの |
| --- | --- | --- | --- |
| stage group空（`killpg(S,0)`=ESRCH またはLinuxで全員zombie） | launcher | 正常終了/timeout/cancel後のstage tree | exit codeのみ |
| Job S `ActiveProcesses==0` | launcher (Windows) | 同上 | `taskkill /T` |
| worker group空 | worker_client | worker自身のgroup | — |
| **worker session空 + 脱出なし**（`end_posix_session`） | worker_client（opt-in） | stage group・孫・group移動・孤児を含むworker配下全体 | PID/PGID申告、PIDファイル、`kill(pid,0)`、子thread |
| Job O `ActiveProcesses==0` | worker_client (Windows) | nestしたSを含むworker配下全体 | — |

失敗時: どの証明も得られなければ `ChildExitUnconfirmedError`（内側）/ `session_exit_unproven`・`supervisor_job_exit`
（外側）→ 予約exit・recovery_required。CANCELLEDや正常exitで上書きしない。診断は固定code・phaseのみで、PID等の生値や
request payloadは出さない。

## 4. OS別の成立条件

| OS / 条件 | 結論 |
| --- | --- |
| Linux ≥5.3、`/proc` が読める、`hidepid` が 0/1 以外でない、pidfdあり | **成立**（実process試験 PASS、§6）。`hidepid=1` は読取り拒否→False、`hidepid=2/invisible` は検出してFalse |
| Linux: `setsid()` した子孫で、走査時に親がまだ生きている | 検出して停止、ただし**False（fail closed）** |
| Linux: `setsid()` した子孫で、走査前に親が終了済み | **検出不能（残る抜け道）**。stage runnerと既知のnative推論libは `setsid` しない。完全に閉じるには cgroup v2（委譲された書込み可能cgroup、`cgroup.kill`・`populated=0`）が必要。CI/コンテナで委譲がないため本PRでは未実装 |
| Linux: 走査中にmemberがforkして親が終了（非原子的走査の見落とし） | 走査前後の最後のPIDが変わるので、その空走査は証明に使わず再走査で子を発見・停止（回帰試験あり）。走査中に `pid_max` 個ちょうどPIDが割り当たって値が一周して戻る場合のみ理論上見落としうる |
| Linux: 走査が静止しない（他processのfork/thread生成が続く）/ `/proc/loadavg` 読取り不可 | False（fail closed、試験あり） |
| Linux: memberへのsignalが拒否（setuid等）/ 停止証明timeout / 自sessionの指定 / leader≤1 | False（fail closed、試験あり） |
| macOS・その他POSIX | `/proc` もsession列挙の可搬手段もないため **常にFalse**。gate維持。runnerなし → NOT_RUN |
| Windows（nested Job Object） | 既存方式で成立する設計。workerのTerminateProcess後に外側Jobが空を証明、venv redirector配下の実interpreterと孫が外側Jobのmember、breakaway要求の子もstage Jobに残る → **Windows CIでのみ試験**（ローカルNOT_RUN、結果はPR本文） |

## 5. 比較した他案（採らなかった理由）

- **IPCでのPID/PGID申告・ack付き登録**: 自己申告で証拠にならず、登録前の逃げ窓とPID再利用を新たに作る。wire変更も要る。
- **外側所有者がstageを代理起動（spawn broker）**: pipeのfd受渡し（SCM_RIGHTS）やGUI側の起動責務が増え、B3契約の変更が大きい。
  session境界で同じ「外側が起動前から境界を持つ」性質が既存の起動だけで得られる。
- **cgroup v2**: Linuxで最も強い（`setsid` 脱出も走査の競合も閉じる。`cgroup.events` の `populated=0` は原子的な空証明）。
  委譲が環境依存（systemd user session等）で、CI/コンテナで使えない。真の停止証明として扱うなら本命。将来の上乗せ候補
  （利用可能時だけ追加証拠にする、不可ならsession方式で抜け道を記録）。session方式は「封じ込め」ではなく最善努力の掃引＋
  不確実時拒否である。
- **PR_SET_PDEATHSIG**: 直接の子のみ、親「thread」の終了で発火（Pythonの非main threadからPopenすると誤発火）、孫は対象外、証拠にならない。
- **GUIプロセスを subreaper に**: GUI全体の孤児を引き取るためreaperが必要になり、他の子の待機と干渉する。最小ではない。

**private IPC拡張は不要**: 境界は外側所有者が作るsessionで、子からの申告を受け取らない。将来wire追加が必要になる場合
（例: cgroup pathの受渡し）は、`stage_revision` を上げ、未知版は双方で拒否、値はprivate projectionのみ（ログ・env・argvに出さない）とする。

## 6. 試験（2026-12-18、Linux 4 vCPU コンテナ, kernel 6.x, Python 3.12）

実process（合成stage、別venvのinterpreter、`synthetic-native-gil`: 孫を起動し、`ctypes.PyDLL` 経由でGILを保持したまま
`pause()`/`Sleep(INFINITE)` に入る。heartbeat threadの停止でPython threadが動かないことを毎回確認）:

| 試験 | 種別 | Linux |
| --- | --- | --- |
| launcherのtimeout/cancelがGIL保持中のstage treeを停止・証明（孫含む、pidfdで独立確認） | 実process | PASS |
| worker強制終了 → 対照: worker group証明は「空」なのにstage子と孫が2秒後も生存（EOF自己回収不能を実証） → `end_posix_session` がTrue、両方停止、session内生存0、無関係processは生存 | 実process | PASS |
| workerを起動から0.0/0.3/1.0秒後に強制終了（stageの起動前後を含む任意の時点）→ session空を証明 | 実process | PASS |
| group移動した孤児（親終了済み、第3のgroup）をsessionで回収 | 実process | PASS |
| `setsid` 脱出（親生存）→ 脱出子孫も停止、結果はFalse | 実process | PASS |
| 走査中にmemberがforkして終了（走査に孫が現れない競合をhookで同期再現）→ その空走査はTrueにせず、再走査で孫を停止してからTrue。修正前の実装では孫が生存したままTrue（試験が失敗することを確認） | 実process + 走査hook | PASS |
| 最後のPIDが静止しない / 読めない → 生存memberがいなくてもFalse | mock注入 | PASS |
| signal拒否 / `/proc` 読取り拒否 / hidepid / 停止しない / 非Linux → False、対象は停止されない | mock注入 + 実process | PASS |
| 自session・leader≤1を拒否、PID再利用（starttime不一致）では signal しない | 実process | PASS |
| `WorkerClient` 既定（off）: 別groupのsession memberは残る＝従来どおり（だからgate維持）。on: 停止、unconfirmedなし | 実process | PASS |
| `WorkerClient` on + 証明不能 → `child_exit_unconfirmed`・`descendants_unverified`・`session_exit_unproven` | mock注入 | PASS |
| Windows: 外側Job O が worker強制終了後に空を証明、stage/孫が O のmember、breakaway要求の子も stage Job に残りともに終了 | 実process | Windows CIのみ（ローカルNOT_RUN） |
| D1-A既存（正常/異常順序/ID/exit/EOF/入力hash/OOM/cancel/timeout/親SIGKILL・孫回収/B3 gate拒否） | 実process | PASS（回帰） |
| macOS | — | NOT_RUN |
| 実GPU・実モデル・Windows実機 | — | NOT_RUN |

## 7. B3 gate の解除条件（オーナー判断、本PRでは外さない）

1. A/Bのfactoryを子側で接続し、`runner.resolve_backend` の固定表に実adapterを追加（統合タスク）。
2. `worker_client` が POSIX で `prove_session=True` を常に使い、Falseを recovery_required として扱う（本PRの経路）。
   macOS等で証明手段がない場合は、そのOSではstage-process経路を使わない（gate維持）。
3. Linuxの残る抜け道（親終了済みの `setsid` 脱出）と、静止しない環境で証明できない（False）ことを許容するか、cgroup v2を必須にするかを決める。
4. Windowsは外側Job Oの空証明が既に `worker_client` にある（`supervisor_job_exit`）。Windows CIの本試験PASSを確認する。
5. B3 progressへの写像、diagnosticsのstage outcome記録、stage別venvの起動（`StageRuntime.interpreter`）を統合で決める。
6. 以上の後に `run_stage` の `UTTERAN_PROFILE` 拒否を外し、B3 worker内から実stageを1つずつ起動する受入試験を通す。

## 8. A/B接続後に追加する試験

- 実adapter（faster-whisper/whisper.cpp/pyannote）のstage子をB3 worker配下で起動し、推論中のworker強制終了 → session/Job空証明。
- whisper.cpp native子（stage子の孫）を含むtreeの回収、OpenVINO/Vulkan runtimeが作るthread/子processの有無確認。
- stage別venv（実profile）での venv redirector 起動競合（Windows実機）。
- CUDA/XPU実機でのVRAM解放確認（終了証明後に次jobが確保できること）。
- 長時間推論中のcancel → grace → 強制停止 → 証明、の所要時間の実測。

## 9. 変更点の一覧

- `src/utteran/stages/launcher.py`: POSIXのstage子を `process_group=0`（同session・新group）で起動。docstring更新。gate維持。
- `src/utteran/stages/runner.py`: EOF自己回収をgroup長に限定し、`main()` からのみ有効化。
- `src/utteran/stages/synthetic.py`: 試験用 `synthetic-native-gil`（孫 + GIL保持native待機 + heartbeat）。backend表は変更なし。
- `src/utteran_gui/processes.py`: `end_posix_session`（Linux、pidfd照合、脱出検出、fail closed）。
- `src/utteran_gui/worker_client.py`: `prove_session`（既定off）と `session_exit_unproven`。
- 試験: `tests/test_stage_supervision.py`（新規）、`tests/test_worker_client.py`（session証明の回帰2件）。

既知の観察（変更なし）: `utteran.devices` のisolated probeはPOSIXで `start_new_session` を使うため、worker強制終了時には
worker sessionの外に出る（既存のgroup証明の外でもある）。`prove_session` onでも、workerが先に停止していると系譜を辿れない。
