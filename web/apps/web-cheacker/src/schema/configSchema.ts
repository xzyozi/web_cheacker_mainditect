import type { ConfigSectionSchema } from "@ops-ui/kit";

export const WEB_CHEACKER_CONFIG_SCHEMA: readonly ConfigSectionSchema[] = [
  {
    section: "scan",
    title: "スキャン設定（scan）",
    description: "並列数と1URLあたりの処理時間監視閾値を設定します。",
    fields: [
      {
        key: "worker_threads",
        label: "同時スキャン数 (worker_threads)",
        type: "number",
        defaultValue: 2,
        min: 1,
        max: 16,
        description: "asyncio セマフォの同時実行数（既定: 2）。",
      },
      {
        key: "timeout_per_url",
        label: "処理時間監視閾値 秒 (timeout_per_url)",
        type: "number",
        defaultValue: 60,
        min: 5,
        max: 600,
        description: "超過時はエラー一覧に記録のみ行います（途中中断はしません）。",
      },
    ],
  },
  {
    section: "notification",
    title: "通知設定（notification）",
    description: "更新時・エラー発生時のメール通知動作を設定します。",
    fields: [
      {
        key: "type",
        label: "通知タイプ (type)",
        type: "select",
        defaultValue: "none",
        options: [
          { value: "email", label: "email（メール送信）" },
          { value: "none", label: "none（通知しない）" },
        ],
      },
      {
        key: "notify_on_error",
        label: "エラー発生時にメール通知する (notify_on_error)",
        type: "boolean",
        defaultValue: false,
        description: "notification.type が email のときのみ送信されます。",
      },
    ],
  },
  {
    section: "screenshot",
    title: "スクリーンショット設定（screenshot）",
    description: "永続画像は users/<プロファイル>/data/images/ へ保存されます。",
    fields: [
      {
        key: "enabled",
        label: "差分検出時に撮影する (enabled)",
        type: "boolean",
        defaultValue: true,
        description: "notification.type に関わらず差分URLを撮影・保存します。",
      },
      {
        key: "temporary_dir",
        label: "一時保存フォルダ (temporary_dir)",
        type: "string",
        defaultValue: "temp_image",
      },
      {
        key: "email_width",
        label: "メール添付画像の幅 px (email_width)",
        type: "number",
        defaultValue: 500,
        min: 100,
        max: 4000,
      },
      {
        key: "permanent_width",
        label: "永続保存画像の幅 px (permanent_width)",
        type: "number",
        defaultValue: 1920,
        min: 100,
        max: 4000,
      },
    ],
  },
];
