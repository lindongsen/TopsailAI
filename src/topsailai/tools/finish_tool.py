'''
  Author: DawsonLin
  Created: 2026-12-02
  Purpose: Register the shared Agent turn-completion function as a tool.
'''

from topsailai.tools.collaboration_tool import (
    TOOL_FINISH_TASK,
    finish_task,
)


TOOLS = {
    TOOL_FINISH_TASK: finish_task,
}

TOOLS_INFO = {
    TOOL_FINISH_TASK: {
        "type": "function",
        "function": {
            "name": TOOL_FINISH_TASK,
            "description": finish_task.__doc__,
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

FLAG_TOOL_ENABLED = False

