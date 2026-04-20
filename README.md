# CodeBrain

GitHub 代码库智能分析与问答系统，提供代码索引、智能问答、文档生成、安全扫描、测试生成和调用链分析等核心功能。

## 功能特性

### 📚 代码索引
- 支持从 GitHub 仓库拉取代码
- 构建代码符号表和调用关系图
- 支持增量索引和更新

### 🤖 智能问答
- 基于 RAG 技术的代码库问答
- 支持自然语言查询代码功能
- 提供详细的代码解释和使用示例

### 📝 文档生成
- 自动生成函数和类的文档
- 支持 Google 风格的 Python 文档字符串
- 生成项目结构和模块说明

### 🔒 安全扫描
- 检查代码中的安全漏洞
- 分析依赖包的安全风险
- 提供安全建议和修复方案

### 🧪 测试生成
- 自动生成 pytest 测试用例
- 覆盖关键功能和边界情况
- 支持测试结果分析

### 🔗 调用链分析
- 可视化函数调用关系
- 分析代码执行流程
- 识别潜在的性能瓶颈

## 快速开始

### 环境要求
- Python 3.8+
- Git
- 依赖包：详见 `requirements.txt`

### 安装

1. 克隆仓库
```bash
git clone https://github.com/Yangqingyu01/CodeBrain.git
cd CodeBrain
```

2. 安装依赖
```bash
pip install -r requirements.txt
```

3. 配置环境变量
```bash
cp .env.example .env
# 编辑 .env 文件，设置 OpenAI API 密钥等配置
```

### 使用方法

#### Web 界面
```bash
python main.py
# 访问 http://localhost:8000
```

#### 命令行接口
```bash
# 索引 GitHub 仓库
python -m codebrain.cli index --repo https://github.com/username/repository

# 生成文档
python -m codebrain.cli docgen --file path/to/file.py

# 安全扫描
python -m codebrain.cli security --dir path/to/directory

# 生成测试
python -m codebrain.cli testgen --file path/to/file.py

# 分析调用链
python -m codebrain.cli callchain --file path/to/file.py --function function_name
```

## 项目结构

```
CodeBrain/
├── codebrain/             # 核心代码
│   ├── callchain/         # 调用链分析
│   ├── docgen/            # 文档生成
│   ├── indexer/           # 代码索引
│   ├── qa/                # 智能问答
│   ├── security/          # 安全扫描
│   ├── testgen/           # 测试生成
│   ├── web/               # Web 界面
│   ├── cli.py             # 命令行接口
│   └── config.py          # 配置文件
├── tests/                 # 测试代码
├── .env.example           # 环境变量示例
├── .gitignore             # Git 忽略规则
├── main.py                # 主入口
└── requirements.txt       # 依赖文件
```

## 核心模块

### 1. 代码索引模块
- **repo_fetcher.py**: 从 GitHub 拉取代码仓库
- **code_indexer.py**: 解析代码并构建索引
- **symbol_table.py**: 管理代码符号和依赖关系

### 2. 智能问答模块
- **engine.py**: 基于 RAG 的问答引擎，处理用户查询并返回相关代码信息

### 3. 文档生成模块
- **generator.py**: 分析代码结构，生成标准化的文档字符串

### 4. 安全扫描模块
- **scanner.py**: 检测代码中的安全漏洞
- **dep_checker.py**: 分析依赖包的安全风险

### 5. 测试生成模块
- **generator.py**: 根据代码结构自动生成测试用例

### 6. 调用链分析模块
- **analyzer.py**: 分析函数调用关系，构建调用图

### 7. Web 界面模块
- **app.py**: FastAPI 应用主入口
- **api/routes.py**: API 路由定义
- **static/index.html**: 前端可视化界面

## 技术栈

- **后端**: Python 3.8+, FastAPI
- **前端**: HTML, JavaScript, D3.js
- **AI 模型**: OpenAI API, GLM (可选)
- **代码分析**: AST 解析, 符号表构建
- **数据存储**: 本地文件系统

## 配置说明

在 `.env` 文件中配置以下参数：

- `OPENAI_API_KEY`: OpenAI API 密钥
- `LLM_MODEL`: 使用的语言模型 (默认: gpt-4)
- `INDEX_PATH`: 索引存储路径
- `MAX_TOKENS`: LLM 最大令牌数
- `TEMPERATURE`: 生成温度参数

## 示例使用

### 索引 GitHub 仓库
```bash
python -m codebrain.cli index --repo https://github.com/Yangqingyu01/A-local-document-intelligent-question-answering-system-based-on-LangChain.git
```

### 生成函数文档
```bash
python -m codebrain.cli docgen --file codebrain/qa/engine.py
```

### 分析调用链
```bash
python -m codebrain.cli callchain --file codebrain/qa/engine.py --function ask_question
```

## 贡献指南

1. Fork 本仓库
2. 创建功能分支 (`git checkout -b feature/AmazingFeature`)
3. 提交更改 (`git commit -m 'Add some AmazingFeature'`)
4. 推送到分支 (`git push origin feature/AmazingFeature`)
5. 打开 Pull Request

## 许可证

本项目采用 MIT 许可证 - 详见 [LICENSE](LICENSE) 文件

## 联系方式

- 项目链接: [https://github.com/Yangqingyu01/CodeBrain](https://github.com/Yangqingyu01/CodeBrain)
- 问题反馈: [GitHub Issues](https://github.com/Yangqingyu01/CodeBrain/issues)

---

*CodeBrain - 让代码分析更智能*