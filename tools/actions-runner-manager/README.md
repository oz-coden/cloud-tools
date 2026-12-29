# Actions Runner Manager

GitHub Actions の手動ジョブに合わせて、Google Compute Engine に使い捨てのセルフホストランナーを用意します。VM は 1 ジョブ専用で、終了後に削除を要求します。

| 実行方式 | 使いどころ | 対象ジョブ |
| --- | --- | --- |
| [端末で 1 回監視](#端末で-1-回監視) | 手元から起動と回収を試す | Linux 環境を確認する `Runner pilot` |
| [Webhook で自動起動](auto/) | 端末を開かずに手動ジョブを処理する | `Runner pilot` または Node.js 24・26 の `Runner check` |

**両方式は同じ対象で同時に動かさないでください。** 端末で実行する `runner.py` は Webhook 版の起動枠、予算通知、起動期限を参照しません。

## 実行環境の条件

- 全ワークフロー、依存関係、書き込み者を信頼できる非公開リポジトリで使います。外部からの PR や未確認のコードを実行する環境は避けてください。ランナーのラベルだけでは他のジョブを隔離できません。[GitHub の安全な利用ガイド](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners) も参照してください。
- Google Cloud に、課金と Compute Engine API が有効な専用プロジェクトを用意します。既定の VPC、外部 IPv4、外向きの HTTPS を使用します。既存の受信ルールと内部ネットワークへの到達範囲も確認します。
- VM にサービスアカウントは付けず、プロジェクト共通の SSH 鍵も引き継ぎません。ランナーの一時登録に使う JIT 設定は VM のメタデータに入ります。メタデータを参照できる人を限定してください。

## 端末で 1 回監視

### 1. 実行先を準備する

対象の非公開リポジトリの既定ブランチに [runner-pilot.yml](runner-pilot.yml) を `.github/workflows/runner-pilot.yml` として配置します。サンプルはチェックアウトを行わず、Linux、CPU アーキテクチャ、カーネル、CPU 数を確認します。

制御端末には Python 3.11 以上、GitHub CLI、Google Cloud CLI を用意してください。GitHub では対象リポジトリの管理権限と Actions・Contents の読み取り、Google Cloud では請求リンクの参照と VM・ディスクを操作する権限が必要です。

### 2. 設定を確認する

[リポジトリのルート](../../) から実行します。認証済みの `gh` と `gcloud` を使用し、対象とプロジェクト ID を置き換えてください。

```bash
cd tools/actions-runner-manager
TARGET=owner/private-repository
PROJECT=your-runner-project
python3 runner.py --repo "$TARGET" --project "$PROJECT"
```

ここでは VM を作成しません。対象リポジトリ、課金の有効状態、既存の試験 VM、ランナー配布物とその SHA-256 ダイジェスト、既定ブランチのコミットを確認します。VM の作成権限やゾーンの空き状況は起動時に判明します。

### 3. 1 ジョブを実行する

次のコマンドは対象ジョブを検出すると **料金が発生する VM を 1 台作成**します。監視プロセスは 1 つだけ起動し、回収が済むまで端末を開いておきます。

```bash
python3 runner.py --repo "$TARGET" --project "$PROJECT" --watch-once
```

1. `Waiting for one manual pilot job` が表示されたら、実行先の **Actions → Runner pilot → Run workflow** で既定ブランチを選びます。
2. 監視開始時のコミットと一致する手動実行を 10 秒間隔で最大 60 回探します。すでに待機中のジョブも対象です。
3. ジョブを検出したら、Ubuntu 24.04、`e2-standard-4`、ブートディスク 30 GB の VM を作成します。既定のゾーンは `us-central1-a` です。変更する場合は確認と起動の両方に `--zone` を指定します。
4. ジョブが成功し、割り当てられたランナー名が一致したら終了コード 0 を返します。ジョブ終了時や監視エラー時には VM の削除を要求します。

## 終了後の確認

```bash
gcloud compute instances list --project="$PROJECT" --filter=labels.purpose=sarm-pilot
gcloud compute disks list --project="$PROJECT"
```

VM には稼働時間 30 分で削除する設定を、ブートディスクには VM と一緒に削除する設定を付けます。作成中の通信断や端末の強制終了でリソースが残る場合があります。表示された VM 名とゾーンを照合し、実行先の Actions と **Settings → Actions → Runners** で待機ジョブやオフライン登録も確認してください。

[ローカルテスト](../../README.md#ローカルで検証する) · [Webhook 版の設定](auto/)
