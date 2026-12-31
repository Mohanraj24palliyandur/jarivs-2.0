import json
import logging
from typing import Dict, Any, List, Callable
from core.tools.system_tools import (
    open_application,
    close_application,
    close_browser_tabs,
    get_system_status,
    play_music_or_video,
    run_python_code,
)
from core.tools.leetcode_tools import get_leetcode_daily_challenge, solve_and_submit_leetcode
from core.tools.web_tools import search_web, search_news
from core.tools.file_tools import read_file, write_file, list_directory
from core.tools.memory_tools import forget_fact, list_memories, recall_memory, remember_fact
from core.tools.desktop_tools import (
    control_volume,
    find_files,
    lock_screen,
    manage_clipboard,
    manage_window,
    media_control,
    organize_folder,
    set_brightness,
    take_screenshot,
)
from core.tools.productivity_tools import manage_reminders, manage_routines, manage_tasks
from core.optimizer import run_full_optimization

logger = logging.getLogger("JARVIS.ToolRegistry")


class ToolRegistry:
    """Manages agent tool definitions, JSON schemas for Qwen 2.5, and dispatch execution."""

    def __init__(self):
        self.tools: Dict[str, Callable] = {}
        self.schemas: List[Dict[str, Any]] = []
        self._register_default_tools()

    def register(self, name: str, func: Callable, schema: Dict[str, Any]):
        """Register a python function as a callable agent tool."""
        if name in self.tools:
            logger.warning("Tool %r is already registered; replacing it.", name)
            self.schemas = [
                s for s in self.schemas if s.get("function", {}).get("name") != name
            ]
        self.tools[name] = func
        self.schemas.append(schema)

    def get_schemas(self) -> List[Dict[str, Any]]:
        """Return all schemas in Ollama/OpenAI standard tool calling format."""
        return self.schemas

    _TOOL_HINTS: Dict[str, tuple[str, ...]] = {
        "open_application": ("open", "launch", "start", "website", "url", "browser", "app", "edge", "chrome", "vscode"),
        "play_music_or_video": ("play", "song", "music", "video", "youtube", "track", "listen"),
        "close_browser_tabs": ("close tab", "close tabs", "close all", "close browser", "chrome", "edge"),
        "close_application": ("close", "quit", "kill", "exit"),
        "get_system_status": ("battery", "charge", "ram", "memory usage", "cpu", "disk", "time", "date", "status", "hardware"),
        "search_web": ("search", "google", "look up", "find out", "weather", "who is", "what is", "price", "latest"),
        "search_news": ("news", "headline", "headlines", "current events"),
        "read_file": ("read file", "open file", "contents of", "inspect file", ".py", ".txt", ".md", ".json"),
        "write_file": ("write file", "save file", "create file", "save to"),
        "list_directory": ("list folder", "list directory", "files in", "dir ", "directory"),
        "run_python_code": ("run python", "execute python", "test code", "verify code", "calculate", "compute", "script"),
        "get_leetcode_daily_challenge": ("leetcode", "daily challenge", "coding problem"),
        "solve_and_submit_leetcode": ("solve", "submit", "leetcode", "daily challenge"),
        "run_full_optimization": ("optimize", "cleanup", "clean cache", "free space", "vacuum"),
        "remember_fact": ("remember", "note that", "save fact", "keep in mind"),
        "recall_memory": ("recall", "what do you know", "did i tell", "my favorite", "my name"),
        "forget_fact": ("forget", "delete memory", "remove memory"),
        "list_memories": ("list memories", "show memories", "what do you remember"),
        "control_volume": ("volume", "mute", "unmute", "louder", "quieter", "sound", "audio"),
        "set_brightness": ("brightness", "dim", "bright"),
        "media_control": ("pause", "resume", "next track", "next song", "previous", "prev", "skip", "stop media"),
        "take_screenshot": ("screenshot", "screen shot", "capture screen"),
        "manage_window": ("window", "windows", "focus", "maximize", "minimize", "restore", "switch to"),
        "manage_clipboard": ("clipboard", "copied", "copy this", "paste"),
        "find_files": ("find file", "find my", "locate", "where is", ".pdf", ".docx"),
        "organize_folder": ("organize", "sort folder", "clean downloads", "downloads"),
        "lock_screen": ("lock", "lock screen", "lock laptop"),
        "manage_tasks": ("task", "tasks", "todo", "to-do", "to do"),
        "manage_reminders": ("remind", "reminder", "reminders", "timer", "alarm"),
        "manage_routines": ("routine", "routines", "workflow", "morning briefing", "coding mode", "focus mode"),
    }

    def select_schemas_for_query(self, query: str, max_tools: int = 2) -> List[Dict[str, Any]]:
        """Return only the top 1-2 relevant tool schemas so small local models stay fast (~2-3s)."""
        lowered = (query or "").strip().lower()
        if not lowered:
            return []

        scored: List[tuple[int, Dict[str, Any]]] = []
        for schema in self.schemas:
            name = schema.get("function", {}).get("name", "")
            hints = self._TOOL_HINTS.get(name, ())
            score = sum(2 if " " in h else 1 for h in hints if h in lowered)
            if score > 0:
                scored.append((score, schema))

        if scored:
            scored.sort(key=lambda pair: pair[0], reverse=True)
            return [schema for _score, schema in scored[:max_tools]]

        # If no explicit tool keyword matched, expose search/memory only for lookup-style prompts.
        if any(cue in lowered for cue in ("today", "current", "now", "when", "where", "who", "my ", "check")):
            fallback_names = {"search_web", "recall_memory", "get_system_status"}
            return [
                s for s in self.schemas if s.get("function", {}).get("name") in fallback_names
            ]
        return []

    @staticmethod
    def _coerce_arguments(arguments: Any) -> Dict[str, Any]:
        """Ollama usually sends a dict, but some models send a JSON string."""
        if arguments is None or arguments == "":
            return {}
        if isinstance(arguments, dict):
            return arguments
        if isinstance(arguments, str):
            try:
                parsed = json.loads(arguments)
            except ValueError:
                logger.warning("Could not decode tool arguments: %r", arguments[:200])
                return {}
            return parsed if isinstance(parsed, dict) else {}
        return {}

    def execute(self, tool_name: str, arguments: Any) -> str:
        """Execute a tool by name with arguments and return a result string."""
        func = self.tools.get(tool_name)
        if not func:
            available = ", ".join(sorted(self.tools)) or "none"
            return f"Error: Tool '{tool_name}' not found. Available tools: {available}"

        kwargs = self._coerce_arguments(arguments)

        try:
            logger.info("Executing tool '%s' with args: %s", tool_name, kwargs)
            return str(func(**kwargs))
        except TypeError as exc:
            # Bad or missing arguments – tell the model precisely what to fix.
            logger.error("Bad arguments for tool '%s': %s", tool_name, exc)
            return f"Tool '{tool_name}' was called with invalid arguments: {exc}"
        except Exception as exc:
            logger.exception("Error executing tool '%s'", tool_name)
            return f"Tool execution failed: {exc}"

    def _register_default_tools(self):
        """Register system, web, file, leetcode, and optimizer tools."""

        # 1. Open Application / Website
        self.register(
            name="open_application",
            func=open_application,
            schema={
                "type": "function",
                "function": {
                    "name": "open_application",
                    "description": "Open a Windows desktop application, website URL, or run a web search. Use for: notepad, calculator, edge, chrome, youtube.com, github.com, any URL.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "target": {
                                "type": "string",
                                "description": "App name ('edge', 'chrome', 'calc', 'notepad', 'leetcode') or website URL ('youtube.com') or search query."
                            },
                            "browser_name": {
                                "type": "string",
                                "description": "Browser to use: 'edge', 'chrome', 'firefox'. Defaults to 'edge'.",
                                "default": "edge"
                            }
                        },
                        "required": ["target"]
                    }
                }
            }
        )

        # 2. Play Music or Video on YouTube (Autoplay)
        self.register(
            name="play_music_or_video",
            func=play_music_or_video,
            schema={
                "type": "function",
                "function": {
                    "name": "play_music_or_video",
                    "description": "Search and immediately play a song, music track, or video on YouTube with autoplay. Use when user says 'play', 'song', 'music', or 'video'.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Song title, artist name, or video keywords to search and play on YouTube."
                            },
                            "browser_name": {
                                "type": "string",
                                "description": "Browser to use ('edge', 'chrome'). Default is 'edge'.",
                                "default": "edge"
                            }
                        },
                        "required": ["query"]
                    }
                }
            }
        )

        # 3. Close Browser Tabs
        self.register(
            name="close_browser_tabs",
            func=close_browser_tabs,
            schema={
                "type": "function",
                "function": {
                    "name": "close_browser_tabs",
                    "description": "Close all open browser tabs and browser windows (Chrome, Edge, Firefox, Brave). Use when user says 'close all tabs', 'close the browser', 'close chrome', 'close edge'.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "browser_name": {
                                "type": "string",
                                "description": "Specific browser ('chrome', 'edge', 'firefox', 'brave') or 'all' to close every browser.",
                                "default": "all"
                            }
                        }
                    }
                }
            }
        )

        # 4. Close Application
        self.register(
            name="close_application",
            func=close_application,
            schema={
                "type": "function",
                "function": {
                    "name": "close_application",
                    "description": "Close an active desktop application by name (e.g. 'calculator', 'notepad', 'spotify', 'vscode').",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "app_name": {
                                "type": "string",
                                "description": "Name of the application to close."
                            }
                        },
                        "required": ["app_name"]
                    }
                }
            }
        )

        # 5. Get System Status
        self.register(
            name="get_system_status",
            func=get_system_status,
            schema={
                "type": "function",
                "function": {
                    "name": "get_system_status",
                    "description": "Get live system telemetry and clock: current local time, date, battery percentage, charging state, CPU usage, RAM usage, and disk space. Always call this whenever asked for the current time, date, battery, RAM, CPU, or disk status.",
                    "parameters": {
                        "type": "object",
                        "properties": {}
                    }
                }
            }
        )

        # 6. Web Search
        self.register(
            name="search_web",
            func=search_web,
            schema={
                "type": "function",
                "function": {
                    "name": "search_web",
                    "description": "Search the internet for recent news, facts, weather, documentation, or any real-time information.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Search keywords or question."
                            }
                        },
                        "required": ["query"]
                    }
                }
            }
        )

        # 7. Read File
        self.register(
            name="read_file",
            func=read_file,
            schema={
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read the contents of a file on disk by its path.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "file_path": {
                                "type": "string",
                                "description": "Absolute or relative path to the file."
                            }
                        },
                        "required": ["file_path"]
                    }
                }
            }
        )

        # 8. Write File
        self.register(
            name="write_file",
            func=write_file,
            schema={
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": "Create or overwrite a file on disk with the provided content.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "file_path": {
                                "type": "string",
                                "description": "Destination file path."
                            },
                            "content": {
                                "type": "string",
                                "description": "Text content to write to the file."
                            }
                        },
                        "required": ["file_path", "content"]
                    }
                }
            }
        )

        # 9. List Directory
        self.register(
            name="list_directory",
            func=list_directory,
            schema={
                "type": "function",
                "function": {
                    "name": "list_directory",
                    "description": "List files and folders inside a given directory path.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "directory_path": {
                                "type": "string",
                                "description": "Directory to inspect. Defaults to current folder '.'."
                            }
                        }
                    }
                }
            }
        )

        # 10. Run Python Code
        self.register(
            name="run_python_code",
            func=run_python_code,
            schema={
                "type": "function",
                "function": {
                    "name": "run_python_code",
                    "description": "Execute a Python code snippet locally to verify algorithm logic, test LeetCode solutions, or run calculations. Returns stdout output or error messages.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "code": {
                                "type": "string",
                                "description": "Python source code to execute."
                            }
                        },
                        "required": ["code"]
                    }
                }
            }
        )

        # 11. LeetCode Daily Challenge
        self.register(
            name="get_leetcode_daily_challenge",
            func=get_leetcode_daily_challenge,
            schema={
                "type": "function",
                "function": {
                    "name": "get_leetcode_daily_challenge",
                    "description": "Fetch today's LeetCode Daily Challenge problem from the official LeetCode API, open the problem page in the browser, and return the full problem statement with examples. Use when user asks about leetcode, daily challenge, or coding problem.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "open_in_browser": {
                                "type": "boolean",
                                "description": "Whether to automatically open the problem in the browser. Default is true.",
                                "default": True
                            },
                            "browser_name": {
                                "type": "string",
                                "description": "Browser to open the problem in ('edge', 'chrome'). Default is 'edge'.",
                                "default": "edge"
                            }
                        }
                    }
                }
            }
        )

        # 12. Solve and Auto-Submit LeetCode Problem (Daily or Specific)
        self.register(
            name="solve_and_submit_leetcode",
            func=solve_and_submit_leetcode,
            schema={
                "type": "function",
                "function": {
                    "name": "solve_and_submit_leetcode",
                    "description": "Automatically solve today's LeetCode Daily Challenge (or a specific LeetCode URL/slug), validate syntax, paste the solution into the editor, and submit on LeetCode.com.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "browser_name": {
                                "type": "string",
                                "description": "Browser to use ('edge', 'chrome'). Default is 'edge'.",
                                "default": "edge"
                            },
                            "problem_url_or_slug": {
                                "type": "string",
                                "description": "Optional LeetCode problem URL or slug (e.g. 'two-sum'). Leave empty for today's daily challenge.",
                                "default": ""
                            }
                        }
                    }
                }
            }
        )

        # 13. System & Cache Optimization
        self.register(
            name="run_full_optimization",
            func=run_full_optimization,
            schema={
                "type": "function",
                "function": {
                    "name": "run_full_optimization",
                    "description": "Clean up temporary audio cache files, free disk space, and optimize the SQLite memory database.",
                    "parameters": {
                        "type": "object",
                        "properties": {}
                    }
                }
            }
        )

        # 14. Recent News
        self.register(
            name="search_news",
            func=search_news,
            schema={
                "type": "function",
                "function": {
                    "name": "search_news",
                    "description": "Search recent news headlines (with source and date) for a topic.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Topic or keywords to find recent news about."
                            }
                        },
                        "required": ["query"]
                    }
                }
            }
        )

        # 15. Remember a fact
        self.register(
            name="remember_fact",
            func=remember_fact,
            schema={
                "type": "function",
                "function": {
                    "name": "remember_fact",
                    "description": "Store a durable fact about the user that should persist across sessions (preferences, deadlines, personal details, project decisions).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "fact": {
                                "type": "string",
                                "description": "The fact to remember, written as a short standalone sentence."
                            },
                            "category": {
                                "type": "string",
                                "description": "identity, preference, project, schedule, or general.",
                                "default": "general"
                            }
                        },
                        "required": ["fact"]
                    }
                }
            }
        )

        # 16. Recall memories
        self.register(
            name="recall_memory",
            func=recall_memory,
            schema={
                "type": "function",
                "function": {
                    "name": "recall_memory",
                    "description": "Search long-term memory for facts related to a query.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "What to search stored memories for."
                            }
                        },
                        "required": ["query"]
                    }
                }
            }
        )

        # 17. Forget a fact
        self.register(
            name="forget_fact",
            func=forget_fact,
            schema={
                "type": "function",
                "function": {
                    "name": "forget_fact",
                    "description": "Delete stored memories matching an ID or keyword. Use when the user asks you to forget something.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "keyword": {
                                "type": "string",
                                "description": "Memory ID or keyword to remove."
                            }
                        },
                        "required": ["keyword"]
                    }
                }
            }
        )

        # 18. List memories
        self.register(
            name="list_memories",
            func=list_memories,
            schema={
                "type": "function",
                "function": {
                    "name": "list_memories",
                    "description": "List recently stored long-term memories.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "limit": {
                                "type": "integer",
                                "description": "How many memories to list. Default 20.",
                                "default": 20
                            }
                        }
                    }
                }
            }
        )

        # 19. Volume Control
        self.register(
            name="control_volume",
            func=control_volume,
            schema={
                "type": "function",
                "function": {
                    "name": "control_volume",
                    "description": "Adjust Windows system audio volume: 'up', 'down', 'mute', or 'unmute'.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "One of 'up', 'down', 'mute', 'unmute'."
                            },
                            "steps": {
                                "type": "integer",
                                "description": "Step count for up/down (default 5).",
                                "default": 5
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        )

        # 20. Brightness Control
        self.register(
            name="set_brightness",
            func=set_brightness,
            schema={
                "type": "function",
                "function": {
                    "name": "set_brightness",
                    "description": "Set laptop screen brightness percentage from 0 to 100.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "level": {
                                "type": "integer",
                                "description": "Brightness level (0-100)."
                            }
                        },
                        "required": ["level"]
                    }
                }
            }
        )

        # 21. Media Playback Control
        self.register(
            name="media_control",
            func=media_control,
            schema={
                "type": "function",
                "function": {
                    "name": "media_control",
                    "description": "Control playing music/video playback ('play_pause', 'next', 'previous', 'stop').",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "One of 'play_pause', 'next', 'previous', 'stop'."
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        )

        # 22. Screenshot
        self.register(
            name="take_screenshot",
            func=take_screenshot,
            schema={
                "type": "function",
                "function": {
                    "name": "take_screenshot",
                    "description": "Capture a screenshot of the screen and save it to disk.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "filename": {
                                "type": "string",
                                "description": "Optional filename without extension."
                            },
                            "open_after": {
                                "type": "boolean",
                                "description": "Open the saved screenshot image.",
                                "default": False
                            }
                        }
                    }
                }
            }
        )

        # 23. Window Manager
        self.register(
            name="manage_window",
            func=manage_window,
            schema={
                "type": "function",
                "function": {
                    "name": "manage_window",
                    "description": "List visible windows or focus, maximize, minimize, or restore a desktop window by title.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "One of 'list', 'focus', 'maximize', 'minimize', 'restore'."
                            },
                            "window_title": {
                                "type": "string",
                                "description": "Partial window title to match (for focus/maximize/minimize/restore).",
                                "default": ""
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        )

        # 24. Clipboard
        self.register(
            name="manage_clipboard",
            func=manage_clipboard,
            schema={
                "type": "function",
                "function": {
                    "name": "manage_clipboard",
                    "description": "Read text currently copied on the Windows clipboard ('read') or copy new text to the clipboard ('write').",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "'read' or 'write'.",
                                "default": "read"
                            },
                            "text": {
                                "type": "string",
                                "description": "Text to copy when action is 'write'.",
                                "default": ""
                            }
                        }
                    }
                }
            }
        )

        # 25. Find Files
        self.register(
            name="find_files",
            func=find_files,
            schema={
                "type": "function",
                "function": {
                    "name": "find_files",
                    "description": "Search for files by name or wildcard pattern across Desktop, Documents, Downloads, or a specific folder.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pattern": {
                                "type": "string",
                                "description": "Filename fragment or glob (e.g. 'resume', '*.pdf')."
                            },
                            "folder": {
                                "type": "string",
                                "description": "Optional starting folder path."
                            }
                        },
                        "required": ["pattern"]
                    }
                }
            }
        )

        # 26. Organize Folder
        self.register(
            name="organize_folder",
            func=organize_folder,
            schema={
                "type": "function",
                "function": {
                    "name": "organize_folder",
                    "description": "Automatically sort messy files in a folder (default '~/Downloads') into Documents, Images, Videos, Audio, Archives, Code, and Installers.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "folder_path": {
                                "type": "string",
                                "description": "Folder to organize (default '~/Downloads').",
                                "default": "~/Downloads"
                            },
                            "dry_run": {
                                "type": "boolean",
                                "description": "Preview changes without moving files.",
                                "default": False
                            }
                        }
                    }
                }
            }
        )

        # 27. Lock Screen
        self.register(
            name="lock_screen",
            func=lock_screen,
            schema={
                "type": "function",
                "function": {
                    "name": "lock_screen",
                    "description": "Lock the Windows laptop screen immediately.",
                    "parameters": {
                        "type": "object",
                        "properties": {}
                    }
                }
            }
        )

        # 28. Persistent To-Do Tasks
        self.register(
            name="manage_tasks",
            func=manage_tasks,
            schema={
                "type": "function",
                "function": {
                    "name": "manage_tasks",
                    "description": "Manage Mohan's persistent To-Do task list: 'add', 'list', 'complete', or 'delete' tasks.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "One of 'add', 'list', 'complete', 'delete'."
                            },
                            "title_or_id": {
                                "type": "string",
                                "description": "Task description (for 'add') or task ID/keyword (for 'complete'/'delete').",
                                "default": ""
                            },
                            "priority": {
                                "type": "string",
                                "description": "'low', 'normal', or 'high'.",
                                "default": "normal"
                            },
                            "due_at": {
                                "type": "string",
                                "description": "Optional due date/time text.",
                                "default": ""
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        )

        # 29. Timers & Reminders
        self.register(
            name="manage_reminders",
            func=manage_reminders,
            schema={
                "type": "function",
                "function": {
                    "name": "manage_reminders",
                    "description": "Set, list, or cancel timed reminders and alarms ('set', 'list', 'cancel').",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "One of 'set', 'list', 'cancel'."
                            },
                            "message_or_id": {
                                "type": "string",
                                "description": "Reminder message (for 'set') or reminder ID/keyword (for 'cancel').",
                                "default": ""
                            },
                            "delay_minutes": {
                                "type": "number",
                                "description": "Minutes from now before reminder fires (e.g. 15).",
                                "default": 0
                            },
                            "at_time": {
                                "type": "string",
                                "description": "Clock time such as '8:30 PM' or '20:30'.",
                                "default": ""
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        )

        # 30. Multi-Step Workflow Routines
        self.register(
            name="manage_routines",
            func=manage_routines,
            schema={
                "type": "function",
                "function": {
                    "name": "manage_routines",
                    "description": "Run, list, or save multi-step automation workflows such as 'morning briefing', 'coding mode', 'focus mode', or custom routines.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": "One of 'run', 'list', 'save'."
                            },
                            "name": {
                                "type": "string",
                                "description": "Routine name (e.g. 'morning briefing', 'coding mode', 'focus mode').",
                                "default": ""
                            },
                            "steps": {
                                "type": "string",
                                "description": "For 'save': semicolon-separated commands (e.g. 'open vscode; open github.com').",
                                "default": ""
                            },
                            "description": {
                                "type": "string",
                                "description": "Optional short description when saving a routine.",
                                "default": ""
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        )
