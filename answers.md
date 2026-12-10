# 穴埋めの答え

[gdgoc_gemma4_chatbot.ipynb](gdgoc_gemma4_chatbot.ipynb) の穴 (`___` / 「ここに書いてね」) の答えです。
ノートブックの各セルの下にも、同じ答えを折りたたみで置いています。

| 穴 | 場所 | 答え | 埋め忘れたとき |
| :--- | :--- | :--- | :--- |
| 1 | Step 2 | 自由 (キャラ設定) | そのまま動く |
| 2 | Step 2 | `0.0`〜`2.0` の数字 (例: `0.7`) | `NameError` |
| 3 | Step 3 | `t` | `NameError` |
| 4 | Step 4 | 自由 (プリセット名とキャラ設定) | そのまま動く |
| 5 | Step 4 | `"system"` | チャット欄に `NameError` |
| 6 | Step 4 | `delta` | チャット欄に `NameError` |

## Step 2: まずは API から AI を呼び出してみよう

```python
res = ask(
    messages=[
        {"role": "system", "content": "あなたは語尾に「ござる」をつける忍者です。"},  # 穴1
        {"role": "user", "content": "自己紹介して！"},
    ],
    temperature=0.7,  # 穴2
    max_tokens=200,
)
print(res.choices[0].message.content)
```

- **穴1**: AI のキャラ設定 (System Prompt)。何を書いても動く
- **穴2**: `0.0`〜`2.0` の数字。低いほど毎回似た答え、高いほど予想外の答えになる

## Step 3: Temperature を変えながら比べてみよう

```python
for t in [0.0, 1.0, 2.0]:
    res = ask(
        messages=[{"role": "user", "content": "新しいお菓子の名前を1つ考えて。名前だけ答えて。"}],
        temperature=t,  # 穴3
        max_tokens=50,
    )
    print(f"temperature={t}: {res.choices[0].message.content}")
```

- **穴3**: `t`。`for t in [...]:` の `t` には、ループのたびにリストの値 (`0.0` → `1.0` → `2.0`) が順番に入る
- よくある間違い: `temperature=0.0` のように数字を直接書くと、3回とも同じ Temperature になり比較にならない

## Step 4: GUI チャットボット

```python
PRESETS = {
    "猫": (  # 穴4: プルダウンに出る名前
        "あなたは猫です。語尾に「にゃ」をつけて話してください。"  # 穴4: キャラ設定
    ),
    ...
}
```

```python
messages = [{"role": "system", "content": str(system_prompt)}]  # 穴5
```

```python
reply = reply + delta  # 穴6
```

- **穴4**: 自由。名前がプルダウンに、キャラ設定がカスタムプロンプト欄に出る
- **穴5**: `"system"`。System Prompt は会話の一番最初に `system` の role で渡す (Step 2 と同じ)
  - よくある間違い: `"role": system` と `"` を付け忘れると、変数 `system` を探してしまいチャット欄に `NameError: name 'system' is not defined` が出る
- **穴6**: `delta`。AI の返事は数文字ずつ届き、`delta` に新しく届いた分が入る。`reply` につなげることで文章が伸びていく
  - よくある間違い: `reply = delta` にすると、最後に届いた数文字しか表示されない
