# cloud-tools

OCI と Google Cloud で仮想マシンの起動を自動化する、独立した 2 つのツールです。

| ツール | 用途 | 実行方法 |
| --- | --- | --- |
| [OCI A1 Launcher](oci-a1-launcher/) | 空きがあれば OCI Ampere A1 インスタンスを最大 1 台作成します。Discord 通知に対応します。 | Linux の cron で定期実行 |
| [Actions Runner Manager](actions-runner-manager/) | GitHub Actions のジョブに使い捨てのセルフホストランナーを用意し、終了後に回収します。 | Google Cloud で手動起動または [Webhook による起動](actions-runner-manager/auto/) |

## 使い方

```sh
git clone https://github.com/oz-coden/cloud-tools.git "$HOME/cloud-tools"
cd "$HOME/cloud-tools"
```

使いたいツールのディレクトリに移動し、各 README に沿って設定します。クラウドの認証情報や設定ファイルは共有しません。仮想マシンの作成やサービスのデプロイには料金が発生する場合があります。

- 以前の OCI A1 Watch を使っている場合は、[既存の監視を移す](oci-a1-launcher/README.md#既存の監視を移す) の手順で状態ファイルを引き継ぎます。
- ランナー管理のスクリプトとワークフローのひな形は `actions-runner-manager/` にあります。外部スクリプトで管理ツールの場所を指定している場合は、このディレクトリを指定してください。

## 検証

[CI](.github/workflows/ci.yml) は GitHub ホストの Ubuntu でツールごとに独立して実行します。クラウド API を模擬し、実際の VM や Webhook は作成しません。ローカルでもリポジトリのルートから各テストを実行できます。

```sh
(cd oci-a1-launcher && python3 -m unittest discover -s tests -v)
(cd actions-runner-manager && python3 -m unittest test_runner auto.test_guard auto.test_provision auto.test_hook auto.test_smoke)
(cd actions-runner-manager && node --test auto/test.mjs)
```

## ライセンス

OCI A1 Launcher は [MIT License](oci-a1-launcher/LICENSE) で配布しています。このライセンスの適用範囲は `oci-a1-launcher/` です。Actions Runner Manager には再利用ライセンスを設定していません。
