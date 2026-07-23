"""AGENT — LangChain project entry point (thin wrapper).

Delegates to ``src.main`` for all logic. This file exists so that
``python main.py`` still works from the project root.
"""

from src.main import main

if __name__ == "__main__":
    main()
