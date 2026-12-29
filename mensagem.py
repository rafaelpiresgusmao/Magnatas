"""Comandos de mensagens privadas."""

import aiohttp
import discord
from discord import app_commands


def setup(bot, only_bot_owner):
    @bot.tree.command(
        name="enviar-mensagem",
        description="Envia uma mensagem privada para um membro do servidor"
    )
    @app_commands.describe(
        membro="Membro que receberá a mensagem privada",
        mensagem="Texto que será enviado na mensagem privada"
    )
    @app_commands.check(only_bot_owner)
    async def enviar_mensagem(
        interaction: discord.Interaction,
        membro: discord.Member,
        mensagem: str
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True
            )
            return

        try:
            await membro.send(
                f"Mensagem enviada pela equipe do servidor **{interaction.guild.name}**:\n\n"
                f"{mensagem}"
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "Não foi possível enviar a mensagem. O membro pode ter as mensagens privadas bloqueadas.",
                ephemeral=True
            )
            return
        except (discord.HTTPException, aiohttp.ClientError):
            await interaction.response.send_message(
                "O Discord recusou o envio da mensagem. Tente novamente mais tarde.",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"Mensagem enviada para {membro.mention}.",
            ephemeral=True
        )

    @bot.tree.command(
        name="enviar-mensagem-todos",
        description="Envia uma mensagem privada para os membros do servidor"
    )
    @app_commands.describe(
        mensagem="Texto que será enviado aos membros do servidor"
    )
    @app_commands.check(only_bot_owner)
    async def enviar_mensagem_todos(
        interaction: discord.Interaction,
        mensagem: str
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        enviados = 0
        falhas = 0

        try:
            membros = interaction.guild.fetch_members(limit=None)
            async for membro in membros:
                if membro.bot:
                    continue
                try:
                    await membro.send(
                        f"Mensagem enviada pela equipe do servidor **{interaction.guild.name}**:\n\n"
                        f"{mensagem}"
                    )
                    enviados += 1
                except (discord.Forbidden, discord.HTTPException, aiohttp.ClientError):
                    falhas += 1
        except (discord.Forbidden, discord.HTTPException, aiohttp.ClientError):
            await interaction.edit_original_response(
                content=(
                    "Não foi possível obter os membros do servidor. "
                    "Verifique se a intenção privilegiada de membros está ativada no Discord Developer Portal."
                )
            )
            return

        await interaction.edit_original_response(
            content=(
                f"Envio concluído. Mensagens enviadas: **{enviados}**. "
                f"Falhas ou DMs fechadas: **{falhas}**."
            )
        )

    return enviar_mensagem
