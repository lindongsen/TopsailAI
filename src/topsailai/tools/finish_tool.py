'''
  Author: DawsonLin
  Created: 2026-12-02
  Purpose: Register the shared Agent turn-completion function as a tool.
'''

from topsailai.tools.collaboration_tool import (
    TOOL_FINISH_TASK,
    finish_task_by_agent,
)
from topsailai.utils import env_tool


# One switch controls the whole capability: when it is off the tool is not
# registered, so the Agent cannot see or call it, and a same-named action does
# not end the turn. Default is off.
FLAG_TOOL_ENABLED = env_tool.EnvReaderInstance.check_bool(
    "TOPSAILAI_TOOL_FINISH_TASK_ENABLED", False
)


TOOLS = {
    TOOL_FINISH_TASK: finish_task_by_agent,
}

TOOLS_INFO = {
    TOOL_FINISH_TASK: {
        "type": "function",
        "function": {
            "name": TOOL_FINISH_TASK,
            "description": finish_task_by_agent.__doc__,
            "parameters": {
                "type": "object",
                "properties": {
                    "final_answer": {
                        "type": "string",
                        "description": "Final answer returned to the caller.",
                    },
                },
                "required": ["final_answer"],
                "additionalProperties": False,
            },
        },
    },
}
