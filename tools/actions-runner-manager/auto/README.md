# GitHub Actions のジョブから一時ランナーを起動する

非公開リポジトリで手動実行したジョブを Webhook で受け取り、Google Cloud 上にジョブ専用の VM を作成します。手元で監視プロセスを動かし続ける必要はありません。

この手順では、対象を 1 リポジトリに限定してランナーを配備し、VM の作成を無効にした状態で接続を確認します。配備済みの場合は [運用とトラブル対応](OPERATIONS.md) を参照してください。

## 1. 実行するジョブを選ぶ

対象リポジトリの既定ブランチに、使うファイルを同名で `.github/workflows/` に配置します。

| ワークフロー | 実行内容 | 必要な起動枠 |
| --- | --- | --- |
| [runner-pilot.yml](../runner-pilot.yml) | Linux 環境の確認。初回の動作確認向け | 1 |
| [runner-check.yml](../runner-check.yml) | Node.js 24 と 26 で `npm ci` と `npm run check` を実行 | 2 |

全ワークフローと依存関係を信頼できる非公開リポジトリだけを対象にします。[実行環境の条件](../README.md#実行環境の条件) を確認してください。同じ対象で `runner.py` を起動しないでください。

## 2. GitHub と Google Cloud を準備する

### GitHub

[GitHub App を作成](https://github.com/settings/apps/new)し、対象リポジトリだけにインストールします。所有者専用にし、App の Webhook は無効にしておきます。この手順ではリポジトリの Webhook を使います。

| Repository permissions | 権限 | 用途 |
| --- | --- | --- |
| Actions | Read-only | ワークフローとジョブの確認 |
| Contents | Read-only | 既定ブランチのコミットの確認 |
| Administration | Read and write | ランナーの一時登録 |

App ID とスラッグ（App の URL 末尾）を控え、App の秘密鍵をリポジトリ外に保存します。GitHub CLI には対象リポジトリの管理権限と Webhook の書き込み権限が必要です。

### Google Cloud

同じ円建て請求先を使う 2 つのプロジェクトを用意します。配備には API の有効化、IAM の設定、Cloud Run のソースビルド、予算と通知の設定を行える権限が必要です。

| 変数 | 役割 |
| --- | --- |
| `PROJECT` | ランナー専用。Cloud Run、Cloud Tasks、Secret Manager、起動台帳、VM を配置 |
| `GUARD` | 予算通知の受信専用。Pub/Sub、受信用の関数、通知記録用バケットを配置 |

**VM の起動を無効にしても、ビルド、イメージや鍵の保管、通知の処理などに料金が発生することがあります。** [予算通知](https://cloud.google.com/billing/docs/how-to/budgets) には遅延があります。設定額は通知と新規起動停止の基準で、請求額の上限を保証しません。

## 3. 設定を確認する

Linux 環境で Bash、Python 3.11 以上、OpenSSL、認証済みの `gh` と `gcloud` を使用します。以下は [リポジトリのルート](../../../) から始めます。以降のコマンドは同じシェルで実行します。

```bash
cd tools/actions-runner-manager
set +x
umask 077
export PROJECT=your-runner-project GUARD=your-guard-project
export TARGET=owner/private-repository
export APP_ID=123456 APP_SLUG=your-runner-app
export PEM="$HOME/your-app.pem" HOOK_FILE="$HOME/.sarm-hook"
export STOP_AT="$(date -u -d '+30 days' +%FT%TZ)"
export MONTHLY_STARTS=20 LIMIT_JPY=900 MAX_RUNNERS=1
export RUNNER_TYPE=e2-standard-2
if [ ! -e "$HOOK_FILE" ]; then
  openssl rand -hex 32 | tr -d '\n' > "$HOOK_FILE"
fi
chmod 600 "$PEM" "$HOOK_FILE"
python3 auto/provision.py
```

値は設定例です。鍵と署名用ファイルは本人のみ読み書きできる通常ファイルを絶対パスで指定します。VM は `us-central1-a`、コントローラは `us-central1` に配置します。

- `STOP_AT` はタイムゾーン付きの期限です。例では設定時から 30 日後です。残り 30 分以下では新規 VM を作成しません。
- `MONTHLY_STARTS` は日本時間の月間起動枠です。1〜999 の整数を指定します。失敗や再試行でも枠を消費する場合があります。
- `LIMIT_JPY` はランナー専用プロジェクトのクレジット控除前の月次予算です。予算監視側のプロジェクトは含みません。
- `MAX_RUNNERS` は 1 または 2 です。Node.js 2 バージョンの並列試験には 2 を使います。`RUNNER_TYPE` は `e2-standard-2` または `e2-standard-4` です。

引数なしの `provision.py` ではプロジェクト、課金の接続状態、GitHub App とインストール権限を確認します。表示された対象と上限を確認してください。

## 4. 配備する

```bash
python3 auto/provision.py --apply "$PROJECT"
```

`link required` と表示された場合は、ランナー側に請求先が未接続です。予算監視側の請求先へ接続する場合に限り、上のコマンドに `--link-from-guard` を追加します。異なる請求先からの切り替えは行いません。

配備は [コントローラ](deploy.sh)、[起動台帳](budget.sh)、[予算監視](guard.sh) の順に進みます。これらを追加で実行する必要はありません。途中で失敗した場合、作成済みのリソースや請求先の接続は残ります。実行結果を確認してから再試行してください。

## 5. Webhook を接続する

```bash
python3 auto/configure_hook.py --repository-hook \
  --project "$PROJECT" --repo "$TARGET" --app-id "$APP_ID" \
  --slug "$APP_SLUG" --key "$PEM" --hook-file "$HOOK_FILE"
```

このコマンドは署名付きの ping を送り、配信先と権限を確認します。設定を書き込むには同じコマンドの末尾に `--apply` を追加します。既存の同一 URL の専用フックは更新されます。

対象リポジトリの **Settings → Webhooks → Recent Deliveries** で ping が HTTP 204 になったことを確認してください。GitHub App 側からも同じイベントを配信すると二重になるので、配信元は 1 つに絞ります。

## 6. 起動を許可する

```bash
python3 auto/status.py
```

初回の予算通知が届くまで新規起動は保留されます。`Enabled: false` と `Budget signal current` を確認したら、次のどちらかを選びます。

- **通常運用を始める場合**は次のコマンドで起動を許可し、対象の **Actions → Runner pilot → Run workflow** で既定ブランチを選びます。待機中のジョブも処理対象になります。
- **Node.js の 2 台構成を先に試す場合**は無効のまま [並列試験](OPERATIONS.md#並列試験) に進みます。

```bash
python3 auto/status.py && gcloud run services update sarm \
  --project="$PROJECT" --region=us-central1 --update-env-vars=ENABLED=true
```

GitHub Actions でランナー名とジョブの結果を確認し、完了後に [VM とディスクの回収](OPERATIONS.md#実行結果と回収を確認する) を確認します。[起動の停止](OPERATIONS.md#起動を止める) と [障害時の確認](OPERATIONS.md#起動しないとき) も参照してください。
