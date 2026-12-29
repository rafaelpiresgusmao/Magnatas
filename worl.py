"""Configuração do canal de reações W/L."""

import json
import os

import discord
from discord import app_commands


CONFIG_FILE = "worl.json"


def load_channels():
    if not os.path.exists(CONFIG_FILE):
        return {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return {}


def save_channels(channels):
    with open(CONFIG_FILE, "w", encoding="utf-8") as file:
        json.dump(channels, file, ensure_ascii=False, indent=2)


CHANNELS = load_channels()
REACTIONS = ("🇼", "🇱")


def setup(bot, only_bot_owner):
    @bot.tree.command(
        name="configurar-worl",
        description="Configura o canal que receberá reações W e L"
    )
    @app_commands.describe(
        canal="Canal de texto onde o bot reagirá às mensagens"
    )
    @app_commands.check(only_bot_owner)
    async def configurar_worl(
        interaction: discord.Interaction,
        canal: discord.TextChannel
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True
            )
            return

        CHANNELS[str(interaction.guild.id)] = canal.id
        save_channels(CHANNELS)
        await interaction.response.send_message(
            f"Canal W/L configurado: {canal.mention}",
            ephemeral=True
        )

    @bot.listen("on_message")
    async def react_worl(message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        configured_channel_id = CHANNELS.get(str(message.guild.id))
        if configured_channel_id is None or int(configured_channel_id) != message.channel.id:
            return

        for reaction in REACTIONS:
            try:
                await message.add_reaction(reaction)
            except discord.Forbidden:
                print(f"Sem permissão para reagir no canal {message.channel.id}.")
            except discord.HTTPException as error:
                print(f"Falha ao adicionar a reação {reaction}: {error}")
                continue

    return configurar_worl
