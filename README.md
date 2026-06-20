# 德州扑克练习台 (Hold'em Practice)

一个**本地单机**的德州扑克练习程序：你（座位 0）对战 5 个不同性格的 AI，
6 人现金桌、**真随机发牌**、实时显示胜率与底池赔率、每手结束自动复盘。

没有任何"做牌"——发牌使用 Python 标准随机数（由操作系统熵播种），
对你不偏不倚，就是用来纯粹练习决策的。

## 特性

- **真随机发牌** + 完整无限注德州扑克规则（盲注、四条街、边池、摊牌），底层用 [`texasholdem`](https://pypi.org/project/texasholdem/)。
- **5 种 AI 性格**：紧凶 TAG / 松凶 LAG / 跟注站 / 老鱼 / 岩石 Nit，各有不同的入池、加注、诈唬倾向。
- **进阶辅助**（轮到你时显示）：
  - 实时**胜率**（蒙特卡洛模拟，对当前存活对手的随机范围）
  - **当前牌型** + 同花/顺子**听牌**提示
  - **底池赔率** + "跟注是否划算"判断
- **复盘**：每手结束摊开所有人底牌，列出你每个决策点当时的胜率与底池赔率。
- **现金局续买**：筹码见底自动补满，可长期连续练习，顶栏显示本场盈亏。
- 纯本地：Python 后端 + 单个 `index.html`，无需 Node、无需联网。

## 安装与运行

需要 **Python 3.11+**（在 3.14 上测试通过）。

```bash
cd hold-em
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python app.py
```

启动后会自动打开浏览器到 `http://127.0.0.1:8000`。
点击「开始游戏」，然后用底部按钮操作：**弃牌 / 过牌 / 跟注 / 加注**（加注可用滑块或快捷尺度）。

## 运行测试

```bash
pip install pytest
python -m pytest -q          # 注意：含蒙特卡洛，约 1 分钟
```

## 项目结构

```
hold-em/
  app.py              # FastAPI 服务器：/events(SSE 推送) + /action + /newhand，自动开浏览器
  poker/
    engine.py         # 封装 texasholdem：连续现金局、驱动回合、状态快照、摊牌复盘
    bots.py           # 5 种性格 AI 决策
    analysis.py       # 牌力评估、蒙特卡洛胜率、底池赔率、牌型/听牌（基于 treys）
  web/index.html      # 单页牌桌 UI（HTML + CSS + 原生 JS）
  tests/              # pytest：胜率合理性、AI 倾向、引擎合法性
```

## 架构说明

- **后端→前端** 用 Server-Sent Events（`/events`）单向推送牌桌快照；AI 逐个行动时
  会带短暂延迟，浏览器据此逐步动画呈现。
- **前端→后端** 你的每次点击是一个普通 `POST /action`。
- 胜率的蒙特卡洛计算放在线程里跑，不阻塞事件循环。
```
