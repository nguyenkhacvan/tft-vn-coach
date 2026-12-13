#!/usr/bin/env python3
"""Auto-setup local LLM for TFT VN Coach (called by run.bat).

If the model file sits next to run.bat, downloads llama-server once if
needed, starts it, and waits for /health. Never blocks the coach:
every failure just means MetaTFT-only mode. See tft_vn_coach/llm_setup.py.
"""
from tft_vn_coach.llm_setup import main

if __name__ == "__main__":
    raise SystemExit(main())
