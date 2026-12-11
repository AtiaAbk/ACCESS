"""Reinforcement Learning (RL) & Adaptive Preference Engine for ACCESS.

Implements a persistent contextual bandit / TD(0) Q-learning policy over
response styles and user-correction memories stored in SQLite.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path


class RLAgent:
    """
    Adaptive Reinforcement Learning agent for ACCESS.

    - Learns user style preferences (concise/chill, deep/technical, witty/playful)
      using TD(0) Q-value updates: Q(s, a) <- Q(s, a) + alpha * (r - Q(s, a))
    - Detects implicit & explicit reward signals from user follow-ups
      (corrections/frustration => negative reward; praise/smooth flow => positive reward).
    - Persists learned Q-values and correction rules in SQLite so ACCESS gets
      smarter and avoids repeating mistakes across sessions.
    """

    DEFAULT_ARMS = ("chill_concise", "deep_technical", "witty_playful")

    NEGATIVE_CUES = (
        "i said",
        "not on",
        "not off",
        "wrong",
        "dumb",
        "stupid",
        "bad answer",
        "bad response",
        "don't do that",
        "thats wrong",
        "that's wrong",
        "no not that",
        "you misunderstood",
        "vul",
        "baje",
    )

    POSITIVE_CUES = (
        "good job",
        "well done",
        "nice",
        "awesome",
        "perfect",
        "smart",
        "love it",
        "haha",
        "lol",
        "thanks",
        "thank you",
        "cool",
        "exactly",
        "great",
        "josss",
        "bhalo",
    )

    def __init__(self, db_path: str | Path | None = None, alpha: float = 0.25):
        if db_path is None:
            db_path = Path(__file__).resolve().parent.parent / "memory" / "rl_policy.db"
        self.db_path = db_path
        self.alpha = alpha
        self._mem_conn = None

        if db_path == ":memory:":
            self._mem_conn = sqlite3.connect(":memory:")
        else:
            self.db_path = Path(db_path)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._last_episode: dict | None = None
        self._init_db()

    def _connect(self):
        if self._mem_conn is not None:
            return self._mem_conn
        return sqlite3.connect(self.db_path)

    def _close(self, conn):
        if self._mem_conn is None:
            conn.close()

    def _init_db(self):
        conn = self._connect()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS q_table (
                context TEXT NOT NULL,
                arm TEXT NOT NULL,
                q_value REAL NOT NULL DEFAULT 0.0,
                pulls INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (context, arm)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS learned_lessons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trigger_text TEXT NOT NULL,
                mistake TEXT NOT NULL,
                correction TEXT NOT NULL,
                reward REAL NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reward_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                context TEXT NOT NULL,
                arm TEXT NOT NULL,
                reward REAL NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        now = datetime.now().isoformat(timespec="seconds")
        for ctx in ("casual", "technical", "general"):
            for arm in self.DEFAULT_ARMS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO q_table (context, arm, q_value, pulls, updated_at)
                    VALUES (?, ?, 0.0, 0, ?)
                    """,
                    (ctx, arm, now),
                )
        conn.commit()
        self._close(conn)

    @staticmethod
    def classify_context(user_input: str) -> str:
        lower = (user_input or "").strip().lower()
        if any(
            kw in lower
            for kw in (
                "code", "python", "bug", "error", "explain", "how does",
                "why", "algorithm", "architecture", "security", "api", "sql",
            )
        ):
            return "technical"
        if any(
            kw in lower
            for kw in ("hi", "hey", "hello", "joke", "roast", "bored", "kemon", "what's up", "whats up")
        ):
            return "casual"
        return "general"

    def select_arm(self, context: str) -> str:
        """Select the highest-Q style arm for the given context (greedy with mild tie-breaking)."""
        conn = self._connect()
        rows = conn.execute(
            "SELECT arm, q_value FROM q_table WHERE context = ? ORDER BY q_value DESC, pulls ASC",
            (context,),
        ).fetchall()
        self._close(conn)
        if not rows:
            return "chill_concise"
        return rows[0][0]

    def detect_reward(self, user_input: str) -> tuple[float, str] | None:
        """Detect explicit/implicit user feedback in a follow-up message."""
        lower = (user_input or "").strip().lower()
        if not lower:
            return None
        if any(cue in lower for cue in self.NEGATIVE_CUES):
            return (-1.0, "negative_correction")
        if any(
            re_word == lower or f" {re_word}" in f" {lower}"
            for re_word in self.POSITIVE_CUES
        ):
            return (1.0, "positive_praise")
        return None

    def update_q(self, context: str, arm: str, reward: float) -> float:
        """Apply incremental TD(0) Q-value update and log reward."""
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._connect()
        row = conn.execute(
            "SELECT q_value, pulls FROM q_table WHERE context = ? AND arm = ?",
            (context, arm),
        ).fetchone()
        old_q, pulls = (row[0], row[1]) if row else (0.0, 0)
        new_q = old_q + self.alpha * (reward - old_q)
        conn.execute(
            """
            INSERT INTO q_table (context, arm, q_value, pulls, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(context, arm) DO UPDATE SET
                q_value = excluded.q_value,
                pulls = excluded.pulls,
                updated_at = excluded.updated_at
            """,
            (context, arm, new_q, pulls + 1, now),
        )
        conn.execute(
            "INSERT INTO reward_history (context, arm, reward, created_at) VALUES (?, ?, ?, ?)",
            (context, arm, reward, now),
        )
        conn.commit()
        self._close(conn)
        return new_q

    def record_lesson(self, trigger_text: str, mistake: str, correction: str, reward: float = -1.0) -> None:
        """Persist a specific user correction so ACCESS avoids repeating the mistake."""
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._connect()
        conn.execute(
            """
            INSERT INTO learned_lessons (trigger_text, mistake, correction, reward, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (trigger_text[:200], mistake[:200], correction[:200], reward, now),
        )
        conn.commit()
        self._close(conn)

    def observe_turn(self, user_input: str) -> float | None:
        """
        Evaluate feedback on the previous turn from the new user message.
        Returns the reward applied if an explicit feedback signal was detected.
        """
        if self._last_episode is None:
            return None

        feedback = self.detect_reward(user_input)
        prev = self._last_episode
        if feedback is not None:
            reward, kind = feedback
            self.update_q(prev["context"], prev["arm"], reward)
            if reward < 0:
                self.record_lesson(
                    trigger_text=prev["user_input"],
                    mistake=prev["response"],
                    correction=user_input,
                    reward=reward,
                )
            return reward

        # Implicit small positive reward when user moves on smoothly without correcting
        self.update_q(prev["context"], prev["arm"], 0.2)
        return None

    def register_episode(self, user_input: str, response: str, context: str, arm: str) -> None:
        self._last_episode = {
            "user_input": user_input,
            "response": response,
            "context": context,
            "arm": arm,
        }

    def get_policy_guidance(self, user_input: str) -> tuple[str, str, str]:
        """
        Return (context, chosen_arm, guidance_text) to steer the LLM's response style
        and inject learned corrections.
        """
        context = self.classify_context(user_input)
        arm = self.select_arm(context)

        style_map = {
            "chill_concise": "Style policy: Be chill, direct, and concise (1-3 crisp sentences unless depth is needed).",
            "deep_technical": "Style policy: Give a thorough, accurate, structured technical explanation with clear reasoning.",
            "witty_playful": "Style policy: Keep it smart, relaxed, and sprinkle in subtle dry wit.",
        }
        guidance_lines = [style_map.get(arm, style_map["chill_concise"])]

        conn = self._connect()
        lessons = conn.execute(
            "SELECT trigger_text, correction FROM learned_lessons ORDER BY id DESC LIMIT 3"
        ).fetchall()
        self._close(conn)
        if lessons:
            guidance_lines.append("Learned user corrections (respect these):")
            for trig, corr in lessons:
                guidance_lines.append(f"- When user asked '{trig[:60]}', user corrected: '{corr[:80]}'")

        return context, arm, "\n".join(guidance_lines)

    def get_stats(self) -> str:
        """Return a formatted summary of the RL policy and learned rewards."""
        conn = self._connect()
        q_rows = conn.execute(
            "SELECT context, arm, q_value, pulls FROM q_table ORDER BY context, q_value DESC"
        ).fetchall()
        hist = conn.execute(
            "SELECT COUNT(*), COALESCE(AVG(reward), 0.0) FROM reward_history"
        ).fetchone()
        lesson_count = conn.execute("SELECT COUNT(*) FROM learned_lessons").fetchone()[0]
        self._close(conn)

        episodes, avg_reward = hist[0], hist[1]
        lines = [
            "🧠 [bold cyan]ACCESS Reinforcement Learning Policy Status[/bold cyan]",
            f"• Total Reward Updates: {episodes} | Average Reward: {avg_reward:+.2f}",
            f"• Learned User Corrections: {lesson_count}",
            "",
            "[bold white]Learned Q-Table (Context → Best Style Arm):[/bold white]",
        ]
        seen = set()
        for ctx, arm, q_val, pulls in q_rows:
            marker = "★" if ctx not in seen else " "
            seen.add(ctx)
            lines.append(f"  {marker} [{ctx:9s}] {arm:15s} | Q={q_val:+.3f} (n={pulls})")
        return "\n".join(lines)
