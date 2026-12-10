# chatbot-workshop

![Python](https://img.shields.io/badge/Python-3.12-blue)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)
![Ollama](https://img.shields.io/badge/Ollama-Gemma%204%20E4B-black)
![Gradio](https://img.shields.io/badge/Gradio-Google%20Colab-orange)

Google Colab と Gemma 4 (E4B) を使って、性格・カスタムプロンプト・Temperature を調整できる GUI 付きチャットボットを作成するハンズオン環境

## 1. 概要

- サークル内 1時間ハンズオン (最大30人同時利用想定) 向けの教材ノートブックと、GPU サーバー側の一時公開バックエンド一式
- 外部へ Ollama を直接晒さず、軽量ガードプロキシと Cloudflare Quick Tunnel 経由で OpenAI 互換 API (`/v1/chat/completions`) を一時提供する

## 2. 仕組み

- **クライアント (Google Colab)**: `openai` SDK + `gradio` によるチャット GUI
- **公開トンネル**: `cloudflared` (アカウント登録不要の Quick Tunnel)
- **ガードプロキシ**: FastAPI + Uvicorn + httpx (Bearer 認証、パス制限、モデル固定、`think: false` 強制、同時実行数・レート制限)
- **推論バックエンド**: Ollama (`gemma4:e4b` / CDI GPU 指定 / 8並列 / Flash Attention + `q8_0` KV キャッシュ)

## 3. 構造

```text
chatbot-workshop
├── gdgoc_gemma4_chatbot.ipynb    - ハンズオン配布用の Google Colab ノートブック (穴埋め形式)
├── answers.md                    - ノートブックの穴埋めの答え
├── .gitignore
├── README.md
└── server/                       - GPU サーバー側の一時公開スタック
    ├── docker-compose.yml
    ├── .env.example              - API キー設定テンプレート
    ├── start.sh                  - スタック起動、GPU ウォームアップ、公開 URL 表示
    ├── stop.sh                   - トンネルおよびコンテナ全停止
    └── proxy/                    - OpenAI 互換の軽量ガードプロキシ
        ├── app.py                - 認証、制限、Ollama /api/chat 変換プロキシ本体
        ├── Dockerfile
        └── requirements.txt
```

## 4. 実行方法

### 4-1. サーバー側の初期準備

`server/` を GPU サーバーへ配置し、API キーを設定してモデルを取得します (初回のみ)。

```bash
cd server
cp .env.example .env
# .env の HANDSON_API_KEY を任意の安全な文字列に変更
docker compose up -d ollama
docker exec handson_ollama ollama pull gemma4:e4b
```

### 4-2. 運用コマンド

| コマンド | 実行内容 |
| :--- | :--- |
| `cd server && ./start.sh` | コンテナ起動、GPU ウォームアップ、一時公開 URL と API キー表示 |
| `cd server && ./stop.sh` | 公開トンネルおよび全コンテナ停止 |
| `docker logs -f --tail 50 handson_proxy` | プロキシのアクセスログ確認 |
| `docker exec handson_ollama ollama ps` | GPU ロード状態およびメモリ使用量確認 |

### 4-3. Colab 側の配布手順

1. `gdgoc_gemma4_chatbot.ipynb` を Google Drive にアップロードして Google Colab で開く
2. 当日 `./start.sh` で発行された `Base URL` と `API Key` を Step 1 セルへ反映して保存する
   - Quick Tunnel は SSE が公式サポート外のため、`curl -N` でトンネル経由のストリーミングを事前確認し、逐次表示されない・途中で切れる場合は `USE_STREAM = False` にしてから配布する
3. 閲覧権限リンクを参加者に共有し、参加者は「ドライブにコピーを保存」して実行する
