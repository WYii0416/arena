# 斗魂竞技场数据

一个纯静态的数据站：国服官方榜单 + 外服数据站（ggez / OP.GG），每天由 GitHub 自动采集、自动发布。
手机浏览器打开网址即可用，**不用装任何东西，不用开电脑**。

---

## 一、先做一次设置（约 10 分钟）

### 1. 在 GitHub 建一个仓库

- 打开 https://github.com/new
- 仓库名随便填，比如 `arena`
- 选 **Public**（公开）——私有仓库用不了免费的 Pages
- 不要勾选 "Add a README file"
- 点 Create

### 2. 把本目录传上去

**方式 A：网页拖拽（不需要装任何软件）**

1. 在新建的仓库页面点 **uploading an existing file**
2. 把本目录里的**所有文件和文件夹**拖进去
   - 注意：`.github` 这个文件夹是隐藏的，Windows 资源管理器里要先打开「显示隐藏项目」才能看到
   - `源码/data_seed` 约 11 MB，上传会慢一点，等它转完
3. 底部填个说明，点 **Commit changes**

**方式 B：命令行（如果你会用 git）**

```bash
git init
git add .
git commit -m "初始化"
git branch -M main
git remote add origin https://github.com/你的用户名/arena.git
git push -u origin main
```

### 3. 打开 Pages

- 仓库 → **Settings** → 左侧 **Pages**
- **Source** 选 **GitHub Actions**（不是 Deploy from a branch）

### 4. 手动跑第一次

- 仓库 → **Actions** 标签
- 左侧选「更新斗魂竞技场数据」
- 右边点 **Run workflow** → 再点绿色的 **Run workflow**
- 等 5–10 分钟（第一次要全量采集，慢一些）

### 5. 拿到网址

跑完后网址是：

```
https://你的用户名.github.io/arena/
```

在手机浏览器里打开这个地址就行。**建议加到桌面**（浏览器菜单 → 添加到主屏幕），以后点图标直接进。

---

## 二、手机上怎么用

- 打开上面的网址 → 自动进手机版
- 想发给别人：直接把这个网址发过去，对方点开就能用，**他什么都不用装**
- 提示「数据更新于 X 月 X 日」是正常的，说明当天的数据已经采到了

---

## 三、数据怎么更新

**自动**：每天北京时间 07:00 / 13:00 / 19:00 各跑一次，跑到新数据就自动发布，你什么都不用做。

**手动**：手机上打开 GitHub App 或手机浏览器进仓库页面 → Actions → 更新斗魂竞技场数据 → Run workflow。适合"我知道今天数据出了，想马上刷新"的情况。

数据源本身一天只更新一次（早上出当日数据），所以跑三次是为了留冗余，不是每次都真变。

---

## 四、这里面的东西是什么

| 路径 | 作用 |
|---|---|
| `.github/workflows/update.yml` | 定时任务：采集 → 合并 → 打包 → 发布 |
| `源码/collect.py` | 采集国服官方接口、外服 ggez、静态元数据 |
| `源码/opgg.py` | 采集 OP.GG 的英雄出装、核心套装、技能顺序 |
| `源码/merge.py` | 合并去重，生成页面数据 |
| `build_mobile.py` | 把整套页面打成单文件 `mobile.html` |
| `页面/` | 页面源码；`data/` 和 `mobile.html` 是构建产物，不进版本库 |
| `源码/data_seed/` | 一份兜底数据，采集失败时用它重建，避免页面空白 |

本地想跑一遍：

```bash
cd 源码 && python collect.py && python merge.py
cd .. && python build_mobile.py
```

然后浏览器打开 `页面/index.html`。

---

## 五、出问题了怎么查

**Actions 里是红叉**
点进那次运行，看是哪一步失败。最常见的是「采集」这一步——GitHub 的服务器在国外，偶尔访问国服接口会超时。这种情况不用管，任务会自动用上一次的数据重建页面，页面不会空白，只是数据旧一天。下一次定时任务通常会自己补上。

**页面打开是白的**
先看 Actions 里「校验产物」是不是通过了。如果那一步报「英雄数异常」，说明数据没采全，本次不会发布，页面上还是上一次的版本。

**想要立刻用本地数据覆盖**
在电脑上跑一遍上面的本地命令，把生成的 `页面/data/` 和 `页面/mobile.html` 提交上去……不用这么做——直接点 Run workflow 更省事。

**改了页面想生效**
提交后跑一次 Run workflow，或者等下一次定时任务。
