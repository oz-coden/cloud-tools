# 一時ランナーの運用

[初回設定](README.md) で使用した `tools/actions-runner-manager/` から実行します。操作前に `PROJECT` が対象のランナー専用プロジェクトを指しているか確認してください。

## 起動を止める

```bash
gcloud run services update sarm --project="$PROJECT" --region=us-central1 \
  --update-env-vars=ENABLED=false
```

新しい VM の作成を止めても、実行中のジョブの完了通知と回収処理は続きます。GitHub で待機している不要なジョブは別途キャンセルします。期限が来てもサービスや保管データは残ります。

## 実行結果と回収を確認する

```bash
gcloud run services logs read sarm --project="$PROJECT" --region=us-central1 --limit=20
gcloud compute instances list --project="$PROJECT" --filter=labels.purpose=sarm-auto
gcloud compute disks list --project="$PROJECT"
```

GitHub のジョブと `sarm-auto-<リポジトリID>-<ジョブID>` のランナーを照合します。`create-requested` は作成要求の受理を示します。起動結果は Compute Engine のオペレーションと GitHub Actions の両方で確認してください。

コントローラは、完了したジョブに対応する管理ラベル付き VM の削除を要求します。完了通知を受け取れなかった場合に備えて、起動枠の確保後に 3 分、10 分、20 分後の再確認を予約します。VM には稼働時間 30 分での自動削除、ブートディスクには VM と同時に削除する設定を付けます。ジョブ終了後は両方の消滅を確認してください。

## 起動しないとき

まず `python3 auto/status.py` で状態を確認します。実行者の権限で Cloud Run と Cloud Storage を照会します。

| 表示・症状 | 確認すること |
| --- | --- |
| `Enabled: false` | 起動が無効。対象と予算を確認してから [起動を許可する](README.md#6-起動を許可する) |
| `Provisioning window closed` | `STOP_AT` まで 30 分以下。期限を延ばす場合は予算と未処理のジョブを先に確認 |
| `No billing notification stored` / `Stale notification` | 当月の通知がないか古い。予算、Pub/Sub、受信用関数のログを確認 |
| `Budget stop` | 当月の停止記録あり。後から低い金額が届いても当月中は再開しない |
| `Monthly slots exhausted` / `launch-limit` | 月間起動枠や予算通知を確認。不要な待機ジョブをキャンセル |
| ジョブが待機したまま | Webhook の配信結果、既定ブランチの最新コミット、ワークフローのファイル名とラベル、キュー、VM の作成結果を確認 |

起動枠は **日本時間の暦月**、予算通知は **米国太平洋時間の暦月** で集計します。月替わりの直後は起動枠が残っていても、予算月に対応する 24 時間以内の通知がなければ起動できません。台帳のオブジェクトを削除すると枠が復活するため、運用中は保持してください。

## 並列試験

専用の非公開リポジトリ 1 件、`MAX_RUNNERS=2`、`ENABLED=false`、空き 2 枠以上で実行します。既定ブランチに [runner-check.yml](../runner-check.yml) と同一のファイルが必要です。GitHub CLI には Actions の実行権限も必要です。

```bash
python3 auto/smoke.py --project "$PROJECT" --repo "$TARGET"
```

事前確認が通ったら、実際に VM を 2 台使う場合のみ次を実行します。試験中はほかのジョブや設定変更を避け、日本時間の月替わりをまたがないようにします。

```bash
python3 auto/smoke.py --project "$PROJECT" --repo "$TARGET" --apply
```

試験中は使用済み枠数に 2 を加えた値を一時上限にします。割り当て待ちが約 7 分、または実行が約 22 分を超えると、この試験のキャンセルを要求します。監視終了後は起動を無効にし、元の月間上限に戻します。実際に消費した枠は戻りません。

`PASS` は両ジョブの成功、ランナー名、2 枠の消費、VM とディスクの回収を確認できたことを示します。成功後に通常運用を開始する場合は、空き 3 枠以上で `--apply --enable-on-success` を指定できます。

中断時は設定が残ることがあります。試験開始時の `Original cap` を `MONTHLY_STARTS` に設定し、次のコマンドで起動を止めてからジョブ、VM、ディスク、台帳を確認してください。

```bash
gcloud run services update sarm --project="$PROJECT" --region=us-central1 \
  --update-env-vars="ENABLED=false,MONTHLY_STARTS=${MONTHLY_STARTS:?}"
```

## コントローラの更新

実行中・待機中のジョブがないときに行います。`PROJECT` にランナー専用のプロジェクト ID を設定し、現在の配信先と起動設定を確認します。

```bash
bash auto/upgrade.sh --check
```

事前確認だけではビルドも配備も行いません。対象リポジトリ、現在のリビジョン、`ENABLED` と `STOP_AT` を確認し、目的に合わせて次のどちらかを実行します。

| コマンド | 更新後の新規 VM 起動 |
| --- | --- |
| `bash auto/upgrade.sh` | 無効にする。状態確認後に手動で再開 |
| `bash auto/upgrade.sh --preserve-enabled` | 現在の有効・無効を維持する。すでに有効な場合は更新後もジョブを処理する |

どちらも `sarm-build` で Dockerfile、service.mjs、boot.sh のみをビルドして配備します。ビルドとイメージの保管には料金が発生する場合があります。起動期限が残り 30 分以下の場合と、配信先が最新リビジョンに 100% 追従していない場合は更新前に停止します。

`Verified live revision` は新しいリビジョンへの切り替えと環境変数・シークレット参照の照合が済んだことを示します。配備後の照合に失敗しても自動では元に戻りません。再試行前に Cloud Run の配信先と起動設定を確認してください。

## 設定

- **Discord 通知**を使う場合は `bash auto/discord.sh` で非表示の入力欄に Webhook URL を入力します。送信内容は開始通知とランナー名です。失敗してもジョブは続行します。`bash auto/discord.sh off` で連携を解除し、不要なシークレットのバージョンは別途無効にします。
- **月間起動枠の変更**は起動を止め、`MONTHLY_STARTS` を設定して `bash auto/budget.sh` を実行します。すでに消費した枠は台帳に残ります。
- **複数のリポジトリ**では `TARGET='owner/one;owner/two'` のように指定します。単一対象用の `provision.py` と `smoke.py` は使えません。請求先と権限を設定した専用環境で、初回設定と同じ環境変数を使い、`bash auto/deploy.sh && bash auto/budget.sh && bash auto/guard.sh` の順に配備します。App を各対象にインストールし、`configure_hook.py` の `--repo` には 1 件ずつ渡します。鍵、起動枠、ネットワークは共有です。
- **App 単位の Webhook** を選ぶ場合は、リポジトリ側の配信を止めて App の設定で `Workflow job` を購読します。`configure_hook.py` は `--repository-hook` を外して使います。配信先と署名鍵は App の全インストールに影響します。

## 配信と起動の仕組み

Cloud Run の `/github` で署名と対象を確認し、ジョブごとに Cloud Tasks に登録します。`/task` は別の鍵で認証します。GitHub App で手動実行、対象リポジトリ、ワークフロー、コミット、ジョブの状態、実行回に対応するラベルを照合します。キューの配信は直列で、同時稼働数が上限に達すると再試行します。再試行回数には限りがあります。

対象を外す場合はジョブの終了と回収を確認し、そのリポジトリの Webhook、`TARGET` の該当項目、App のアクセスを解除します。環境全体を廃止する場合は、専用のサービス、キュー、予算通知、バケット、鍵、IAM、ビルドイメージも確認します。
