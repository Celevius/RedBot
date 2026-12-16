"""Looking up members' display names. Shared by the session calendar and /stats.

Kept here (not in the board) so the features don't depend on each other's internals.
"""

from __future__ import annotations

import discord


async def display_names(client: discord.Client, guild_id: int, user_ids: set[int]) -> dict[int, str]:
    """Display names of these members, from the cache or the API. Members who left are simply missing."""
    guild = client.get_guild(guild_id)
    names: dict[int, str] = {}
    if guild is None:
        return names
    for uid in user_ids:
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.HTTPException:
                continue
        names[uid] = member.display_name
    return names
