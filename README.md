# cloud-tools

OCI で Ampere A1 インスタンスを作成するツールと、Google Cloud で GitHub Actions の一時ランナーを管理するツールを収録しています。必要なツールだけを選んで使えます。

| ツール | 使いどころ | 実行方法 |
| --- | --- | --- |
| [OCI A1 Launcher](tools/oci-a1-launcher/) | Ampere A1 に空きが出たときに 1 台作成したい | Linux の cron で定期実行。作成要求が受理されたら停止 |
| [Actions Runner Manager](tools/actions-runner-manager/) | 非公開リポジトリの手動ジョブに専用の VM を用意したい | 端末で 1 回だけ監視、または [Webhook で自動起動](tools/actions-runner-manager/auto/)。ジョブごとに VM を回収 |

## 使い始める

```bash
git clone https://github.com/oz-coden/cloud-tools.git "$HOME/cloud-tools"
cd "$HOME/cloud-tools"
```

各ツールの README に、必要な権限と起動前の確認手順があります。クラウドの設定や鍵はツールごとに管理します。VM の作成や関連サービスの利用には料金が発生する場合があります。

## ローカルで検証する

リポジトリのルートから、[CI](.github/workflows/ci.yml) と同じテストを実行できます。クラウド API と通知先はテスト内で模擬するため、認証情報は不要です。Linux、Python 3.11 以上、Node.js 24、ShellCheck を使用します。

```bash
(cd tools/oci-a1-launcher && shellcheck run.sh && python3 -m unittest discover -s tests -v)
(cd tools/actions-runner-manager && shellcheck *.sh auto/*.sh && python3 -m unittest discover -v && node --test auto/test.mjs)
```

## ライセンス

[MIT License](tools/oci-a1-launcher/LICENSE) は `tools/oci-a1-launcher/` に適用します。Actions Runner Manager には再利用ライセンスを設定していません。
