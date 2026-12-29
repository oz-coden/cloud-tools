# OCI A1 Launcher

Oracle Cloud Infrastructure の `VM.Standard.A1.Flex` を 1 台作成するためのツールです。1 回の実行で作成要求を最大 1 回送ります。空きがない場合は次の cron 実行まで待ち、要求が受理されたら以降の作成を止めます。Discord 通知は任意です。

## 1. 設定する

Linux、Bash、Python 3.11 以上、`flock`（util-linux）、認証済みの OCI CLI が必要です。cron を実行するユーザーで CLI のリージョンと権限を確認し、既存のサブネット、Arm 対応イメージ、SSH 公開鍵を用意します。

[リポジトリのルート](../../) から実行します。

```bash
cd tools/oci-a1-launcher
umask 077
cp -n config.env.example config.env
chmod 600 config.env
```

[設定例](config.env.example) を基に `config.env` を編集します。1 行に 1 つずつ `KEY=value` と書きます。キーの重複、シェル変数の展開、行末コメントは使えません。

| 設定 | 値 |
| --- | --- |
| `OCI_COMPARTMENT_ID` | 作成先のコンパートメント OCID |
| `OCI_AVAILABILITY_DOMAIN` | 対象リージョン内の可用性ドメイン名 |
| `OCI_SUBNET_ID` / `OCI_IMAGE_ID` | サブネットとイメージの OCID |
| `OCI_SSH_PUBLIC_KEY_FILE` | SSH 公開鍵ファイルの絶対パス |
| `OCI_INSTANCE_NAME` | インスタンスの表示名。同じ名前の未終了インスタンスがあれば作成を見送る |
| `OCI_OCPUS` / `OCI_MEMORY_GB` | 1〜2 OCPU、1〜12 GB の整数。初期値は 2 と 12 |
| `OCI_BOOT_GB` | ブートボリュームのサイズ。50〜100 GB の整数、初期値は 50 |
| `DISCORD_WEBHOOK_URL` | 通知する場合のみ `https://discord.com/api/webhooks/` で始まる URL を指定 |
| `DRY_RUN` | `1` で作成を抑止。実際に作成するときだけ `0` にする |

## 2. 作成せずに確認する

`DRY_RUN=1` のまま次を実行します。

```bash
bash run.sh --status
bash run.sh --check-image
bash run.sh
```

- `--status` はローカルの状態と、ログがあれば作成試行回数を表示します。認証情報は不要です。
- `--check-image` は設定中のイメージと同じ OS・バージョンの A1 対応候補を OCI に問い合わせます。設定は変えません。
- 引数なしの実行では、初回に設定と公開鍵の形式を確認し、既存の VM を照会します。作成権限や空き容量は実際の作成時に判明します。

同一コンパートメント内で、終了済みを除く A1 の合計が作成後に 2 OCPU または 12 GB を超える場合は作成を見送ります。テナンシ全体の使用量、ストレージ、料金は判定しません。[OCI の無料枠の条件](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) と契約内容を確認してください。

## 3. 定期実行する

作成を許可する場合は `DRY_RUN=0` に変更し、`crontab -e` で実行間隔を指定します。次は `$HOME/cloud-tools` に取得した場合の 15 分間隔の例です。

```cron
*/15 * * * * umask 077 && /bin/bash "$HOME/cloud-tools/tools/oci-a1-launcher/run.sh" >> "$HOME/cloud-tools/tools/oci-a1-launcher/watch.log" 2>&1
```

`run.sh` は同じディレクトリ内で多重起動を防ぎます。ホストやディレクトリが異なるとロックも状態も共有されません。同じ対象への監視は 1 つに絞ってください。

## 状態と復旧

```bash
bash run.sh --status
tail -n 15 watch.log
```

ログの時刻は UTC です。作成の進捗は `.watch.json` に記録します。

| 状態 | 動作と対応 |
| --- | --- |
| `ready` | 容量不足なら次回に再試行。HTTP 429 の場合は 30 分から最長 6 時間まで待ち時間を倍増 |
| `uncertain` | 作成結果が不明なため再作成を停止。cron を止め、OCI で処理中・作成済みの VM を確認 |
| `pending` | 作成要求は受理済み。次回は Discord 通知だけを再試行。応答が失われた場合は通知が重複することがある |
| `done` | 通常実行では外部 API を呼ばない。OCI で起動結果を確認して cron の登録を外す |

`uncertain` で再開するときは、作成要求が残っておらず VM も存在しないと確認できた場合に限り、原因を解消してから状態ファイルを退避してください。`DRY_RUN=1` でも保留中の通知は再試行します。すべての処理を止めるには cron を無効にします。

設定ファイル、状態ファイル、ログ、鍵はバージョン管理に含めないでください。

[テスト手順](../../README.md#ローカルで検証する) · [MIT License](LICENSE)
