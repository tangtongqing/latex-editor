# 02 架构设计

## 1. 总体架构

- 前端（Browser）
  - `index.html`：布局与交互控件
  - `app.js`：编辑、自动编译、预览更新
  - `style.css`：双栏布局与响应式样式

- 后端（Python HTTP Server）
  - API：`POST /api/compile`、`GET /api/health`
  - 编译服务：检测编译器，落盘临时 `.tex`，执行编译器
  - 返回：PDF Base64 + 日志 + 编译耗时

## 2. 数据流

1. 用户编辑 LaTeX 源码
2. 前端发送源码到 `POST /api/compile`
3. 后端调用本地 LaTeX 编译器
4. 成功：返回 PDF Base64，前端渲染到 iframe
5. 失败：返回日志，前端展示错误

## 3. 接口定义

### POST /api/compile

请求：

```json
{
  "source": "\\documentclass{article} ..."
}
```

响应（成功）：

```json
{
  "ok": true,
  "engine": "pdflatex",
  "compile_ms": 920,
  "pdf_base64": "JVBERi0xLjQ...",
  "log": "..."
}
```

响应（失败）：

```json
{
  "ok": false,
  "engine": "pdflatex",
  "compile_ms": 870,
  "pdf_base64": "",
  "log": "! Undefined control sequence ...",
  "error": "Compilation failed"
}
```

## 4. 安全与稳定性

- 仅监听本地地址（默认 `127.0.0.1`）
- 编译超时限制，防止长时间阻塞
- 临时目录隔离，编译结束自动清理

## 5. 可扩展点

- WebSocket 实时日志
- 多文件项目结构
- 持久化存储与版本管理
