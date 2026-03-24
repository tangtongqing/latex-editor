# 本地 Overleaf 风格 LaTeX 编辑器（项目级）

这是一个可自用的 LaTeX 在线编辑器项目，支持项目目录树管理与实时 PDF 预览：

- 左侧：项目层级文件树（文件夹/文件）
- 中间：当前文件编辑
- 右侧：PDF 预览
- 支持自动编译与编译日志

## 1. 已实现能力

- [x] 项目级文件管理（树形目录）
- [x] 文件读写 API（按相对路径）
- [x] 新建文件/文件夹
- [x] 删除文件/文件夹
- [x] 导入本地项目文件夹（覆盖当前项目）
- [x] 入口文件编译（默认 `main.tex`）
- [x] 前端自动保存 + 自动编译
- [x] 多标签页快速切换 `.tex` 文件
- [x] PDF 点击反向跳转到源码（SyncTeX）

## 2. 技术选型

- 后端：Python 3（标准库 `http.server` + `subprocess`）
- 前端：原生 HTML/CSS/JavaScript（无额外依赖）
- 编译器：自动检测 `pdflatex` / `xelatex` / `lualatex` / `tectonic`

## 3. 项目结构

- 前端静态资源：`src/static`
- 服务入口：`src/latex_editor_server.py`
- 项目内容根目录：`src/projects/article`

首次启动会自动初始化示例项目：

- `main.tex`
- `sections/introduction.tex`
- `figures/`
- `bibliography/`

## 4. 快速启动

```powershell
cd C:\Users\tangtongqing\Desktop\bin\latex
python src\latex_editor_server.py
```

打开：`http://127.0.0.1:8000`

## 5. 可选环境变量

- `LATEX_EDITOR_HOST`（默认 `127.0.0.1`）
- `LATEX_EDITOR_PORT`（默认 `8000`）
- `LATEX_COMPILE_TIMEOUT`（默认 `20` 秒）
- `LATEX_COMPILER`（可指定完整路径或命令名，如 `pdflatex`）
- `LATEX_TEMP_ROOT`（默认项目内 `src/.tmp`）

## 6. 运行测试

```powershell
python -m unittest discover -s tests -v
```
