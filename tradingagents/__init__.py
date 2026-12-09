"""TradingAgents：多 agent LLM 金融交易框架。"""

__version__ = "0.7.1"

from dotenv import find_dotenv, load_dotenv

# 在包导入时加载 .env，使 DEFAULT_CONFIG 的环境变量覆盖层
# 与所有 LLM 客户端无论由哪个入口启动都能看到用户的 key。
# usecwd=True 从工作目录开始查找，使安装后的控制台脚本
# 找到项目的 .env，而不是去 site-packages 旁边找。调用方已经导出的值
# 永远不会被覆盖。
load_dotenv(find_dotenv(usecwd=True))
load_dotenv(find_dotenv(".env.enterprise", usecwd=True), override=False)
