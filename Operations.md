# 1
启动nexnet的Docker：
```
 bash /mnt/data/ML/start-nexent.sh
```

关闭
```
docker stop $(docker ps -q --filter name=nexent-)
```

qwen模型apikey：
```
sk-ws-H.XHIHHXH.A7fv.MEUCIG9aKZCd3qdTuQJzyhxrDn-WZWROi__fkZ8e3RMO5hZSAiEA7bfx_4uLaGGcvCaEiOi_bz6oz5TaLE1182jA4opf4F8
```


mcp_server 开启指令：
```
cd "/mnt/data/ML/比赛 /ICT" && nohup /mnt/data/ML/venvs/nexent mcp/bin/python mcp_server/server.py > /tmp/medmcp.log 2>&1 &
```
评判指标：
1、提交开发设计文档 Word，需包含项目概述、整体方案设计、知识图谱构建方案、智能体构建方案、原始数据说明、数据处理说明等；

2、Nexent平台上智能体整体设计思路及详细说明，包含Agent配置的完整细节描述，例如模型信息、工具信息、知识库信息、调用关系图、调试迭代经验、示例问答截图等等，同时附上需要同步提交的json文件、知识库和MCP等文件的说明。

技术评分（100%）

•(25%)智能体编排与MCP/Skill深度集成：深度理解Nexent MCP协议核心机制，Skill分层编排逻辑清晰，可完整搭建检索-推理双驱动协同执行流架构，模块解耦性、扩展性强，适配多行业场景迭代需求；

•(25%)资产激活的“业务价值”验证：精准聚焦医疗、金融、制造、政务真实行业痛点，明确企业沉睡数据资产激活路径，跨文档推理、决策溯源的业务应用场景清晰，价值落地逻辑闭环；

•(25%)算法创新性：针对低资源领域场景提出差异化、原创性算法优化方案，半自动化本体构建效率优势明显；

•(25%)系统交互体验与能力沉淀：系统整体架构完整，交互设计贴合用户使用需求，操作逻辑清晰，明确规划可复用Skill工作流模板沉淀方案，具备通用推广价值；