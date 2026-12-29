"""Módulo de sugestões com votação da comunidade e veredito da moderação."""

import json
import os
import discord
from discord import app_commands


CONFIG_FILE = "sugestoes.json"


def default_data() -> dict:
    return {
        "configs": {},
        "suggestions": {},
    }


def load_data() -> dict:
    if not os.path.exists(CONFIG_FILE):
        return default_data()
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            data.setdefault("configs", {})
            data.setdefault("suggestions", {})
            return data
    except (json.JSONDecodeError, OSError):
        return default_data()


def save_data(data: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)


DATA = load_data()


def get_guild_config(guild_id: int | str) -> dict:
    key = str(guild_id)
    configs = DATA["configs"]
    if key not in configs:
        configs[key] = {
            "channel_id": None,
            "approved_channel_id": None,
        }
        save_data(DATA)
    return configs[key]


def is_staff(interaction: discord.Interaction) -> bool:
    permissions = getattr(interaction.user, "guild_permissions", None)
    return bool(permissions and (permissions.administrator or permissions.manage_guild))


def build_suggestion_embed(
    author: discord.User | discord.Member,
    content: str,
    status: str = "pending",
    verdict_by: discord.Member | None = None,
    verdict_reason: str | None = None,
    attachments: list[dict] | None = None,
) -> discord.Embed:
    if status == "approved":
        color = 0x2ECC71  # Verde
    elif status == "rejected":
        color = 0xE74C3C  # Vermelho
    elif status == "analysis":
        color = 0xF1C40F  # Amarelo
    else:
        color = 0x2B2D31  # Cinza escuro original da imagem

    embed = discord.Embed(
        title=f"💡 Sugestão de {author.display_name}",
        description=content or "Sugestão enviada com anexo.",
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    embed.set_thumbnail(url=author.display_avatar.url)

    attachments = attachments or []
    image = next(
        (
            item for item in attachments
            if (item.get("content_type") or "").startswith("image/")
            or item.get("filename", "").lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))
        ),
        None,
    )
    if image:
        embed.set_image(url=image["url"])

    other_attachments = [item for item in attachments if item is not image]
    if other_attachments:
        links = "\n".join(
            f"[📎 {discord.utils.escape_markdown(item.get('filename') or 'Anexo')}]({item['url']})"
            for item in other_attachments[:10]
        )
        embed.add_field(name="Anexos", value=links[:1024], inline=False)

    if status == "approved":
        staff_text = verdict_by.mention if verdict_by else "Staff"
        reason_text = f"\n**Motivo:** {verdict_reason}" if verdict_reason else ""
        embed.add_field(
            name="✅ Sugestão Aprovada",
            value=f"Aprovada por {staff_text}{reason_text}",
            inline=False,
        )
    elif status == "rejected":
        staff_text = verdict_by.mention if verdict_by else "Staff"
        reason_text = f"\n**Motivo:** {verdict_reason}" if verdict_reason else ""
        embed.add_field(
            name="❌ Sugestão Recusada",
            value=f"Recusada por {staff_text}{reason_text}",
            inline=False,
        )
    elif status == "analysis":
        staff_text = verdict_by.mention if verdict_by else "Staff"
        reason_text = f"\n**Motivo:** {verdict_reason}" if verdict_reason else ""
        embed.add_field(
            name="⏳ Em Análise",
            value=f"Colocada em análise por {staff_text}{reason_text}",
            inline=False,
        )

    return embed


def build_vote_view(upvotes: int = 0, downvotes: int = 0, disabled: bool = False) -> discord.ui.View:
    return SuggestionVoteView(upvotes, downvotes, disabled)


class SuggestionVoteView(discord.ui.View):
    """View persistente registrada globalmente para responder aos botões de sugestões."""

    def __init__(self, upvotes: int = 0, downvotes: int = 0, disabled: bool = False):
        super().__init__(timeout=None)
        self.upvote.label = str(upvotes)
        self.downvote.label = str(downvotes)
        for item in self.children:
            item.disabled = disabled

    @discord.ui.button(label="0", style=discord.ButtonStyle.success, emoji="👍", custom_id="sugestao:upvote")
    async def upvote(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_vote(interaction, vote_type="upvote")

    @discord.ui.button(label="0", style=discord.ButtonStyle.danger, emoji="👎", custom_id="sugestao:downvote")
    async def downvote(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_vote(interaction, vote_type="downvote")

    @discord.ui.button(style=discord.ButtonStyle.secondary, emoji="🔨", custom_id="sugestao:verdict")
    async def verdict(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_verdict_button(interaction)


async def handle_vote(interaction: discord.Interaction, vote_type: str):
    if interaction.guild is None or interaction.message is None:
        return

    msg_id = str(interaction.message.id)
    suggestion = DATA["suggestions"].get(msg_id)

    if not suggestion:
        await interaction.response.send_message(
            "Esta sugestão não foi encontrada no banco de dados.",
            ephemeral=True,
        )
        return

    if suggestion.get("status") in ("approved", "rejected"):
        await interaction.response.send_message(
            "Esta sugestão já recebeu um veredito final e não aceita mais votos.",
            ephemeral=True,
        )
        return

    user_id = interaction.user.id
    upvotes: list = suggestion.setdefault("upvotes", [])
    downvotes: list = suggestion.setdefault("downvotes", [])

    if vote_type == "upvote":
        if user_id in upvotes:
            upvotes.remove(user_id)
        else:
            if user_id in downvotes:
                downvotes.remove(user_id)
            upvotes.append(user_id)
    else:
        if user_id in downvotes:
            downvotes.remove(user_id)
        else:
            if user_id in upvotes:
                upvotes.remove(user_id)
            downvotes.append(user_id)

    save_data(DATA)

    new_view = build_vote_view(
        upvotes=len(upvotes),
        downvotes=len(downvotes),
        disabled=suggestion.get("status") in ("approved", "rejected"),
    )
    await interaction.response.edit_message(view=new_view)


async def handle_verdict_button(interaction: discord.Interaction):
    if interaction.guild is None or interaction.message is None:
        return

    bot = interaction.client
    is_owner = await bot.is_owner(interaction.user)

    if not (is_owner or is_staff(interaction)):
        await interaction.response.send_message(
            "Apenas administradores podem dar o veredito.",
            ephemeral=True,
        )
        return

    msg_id = str(interaction.message.id)
    suggestion = DATA["suggestions"].get(msg_id)
    if not suggestion:
        await interaction.response.send_message("Sugestão não encontrada.", ephemeral=True)
        return

    view = VerdictActionView(msg_id=msg_id)
    await interaction.response.send_message(
        "Selecione o veredito para esta sugestão:",
        view=view,
        ephemeral=True,
    )


class VerdictReasonModal(discord.ui.Modal):
    def __init__(self, msg_id: str, status: str, status_title: str):
        super().__init__(title=f"Veredito: {status_title}")
        self.msg_id = msg_id
        self.status = status

    reason = discord.ui.TextInput(
        label="Motivo ou resposta da Staff (opcional)",
        placeholder="Exemplo: Adicionado no update 2.0 / Inviável no momento...",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000,
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return

        if not is_staff(interaction) and not await interaction.client.is_owner(interaction.user):
            await interaction.response.send_message(
                "Apenas administradores podem dar o veredito.",
                ephemeral=True,
            )
            return

        suggestion = DATA["suggestions"].get(self.msg_id)
        if not suggestion:
            await interaction.response.send_message("Sugestão não encontrada.", ephemeral=True)
            return

        channel_id = int(suggestion["channel_id"])
        channel = interaction.guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            try:
                channel = await interaction.guild.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                channel = None

        if channel is None:
            await interaction.response.send_message("Canal da sugestão não encontrado.", ephemeral=True)
            return

        try:
            target_message = await channel.fetch_message(int(self.msg_id))
        except (discord.NotFound, discord.HTTPException):
            await interaction.response.send_message("Mensagem original da sugestão não encontrada.", ephemeral=True)
            return

        reason_text = str(self.reason.value).strip() or None
        suggestion["status"] = self.status
        suggestion["verdict_staff_id"] = interaction.user.id
        suggestion["verdict_reason"] = reason_text
        save_data(DATA)

        author_id = int(suggestion["author_id"])
        author = interaction.guild.get_member(author_id)
        if author is None:
            try:
                author = await interaction.client.fetch_user(author_id)
            except (discord.NotFound, discord.HTTPException):
                author = interaction.user

        new_embed = build_suggestion_embed(
            author=author,
            content=suggestion["content"],
            status=self.status,
            verdict_by=interaction.user,
            verdict_reason=reason_text,
            attachments=suggestion.get("attachments", []),
        )

        disable_buttons = self.status in ("approved", "rejected")
        new_view = build_vote_view(
            upvotes=len(suggestion.get("upvotes", [])),
            downvotes=len(suggestion.get("downvotes", [])),
            disabled=disable_buttons,
        )

        await target_message.edit(embed=new_embed, view=new_view)

        # Envia cópia para canal de aprovadas, se configurado
        config = get_guild_config(interaction.guild.id)
        approved_chan_id = config.get("approved_channel_id")
        if self.status == "approved" and approved_chan_id:
            app_chan = interaction.guild.get_channel(int(approved_chan_id))
            if isinstance(app_chan, discord.TextChannel):
                try:
                    await app_chan.send(
                        content=f"⭐ **Sugestão Aprovada!** (Enviada por <@{author_id}>)",
                        embed=new_embed,
                    )
                except (discord.Forbidden, discord.HTTPException):
                    pass

        # Notifica o autor por DM se possível
        status_pt = {
            "approved": "Aprovada",
            "rejected": "Recusada",
            "analysis": "colocada Em Análise",
        }.get(self.status, self.status)

        try:
            dm_user = await interaction.client.fetch_user(author_id)
            dm_embed = discord.Embed(
                title=f"Sua sugestão foi {status_pt}!",
                description=(
                    f"**Servidor:** {interaction.guild.name}\n"
                    f"**Sugestão:**\n```\n{suggestion['content']}\n```"
                    + (f"\n**Resposta da Staff:** {reason_text}" if reason_text else "")
                ),
                color=new_embed.color,
            )
            await dm_user.send(embed=dm_embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

        await interaction.response.send_message(
            f"Veredito registrado: **{status_pt}** com sucesso!",
            ephemeral=True,
        )


class VerdictActionView(discord.ui.View):
    def __init__(self, msg_id: str):
        super().__init__(timeout=120)
        self.msg_id = msg_id

    @discord.ui.button(label="Aprovar", style=discord.ButtonStyle.success, emoji="✅")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            VerdictReasonModal(self.msg_id, "approved", "Aprovar Sugestão")
        )

    @discord.ui.button(label="Recusar", style=discord.ButtonStyle.danger, emoji="❌")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            VerdictReasonModal(self.msg_id, "rejected", "Recusar Sugestão")
        )

    @discord.ui.button(label="Em Análise", style=discord.ButtonStyle.primary, emoji="⏳")
    async def analysis(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            VerdictReasonModal(self.msg_id, "analysis", "Colocar em Análise")
        )


def setup(bot, only_bot_owner):
    bot.add_view(SuggestionVoteView())

    @bot.tree.command(
        name="configurar-sugestoes",
        description="Configura o canal de sugestões e permissões da equipe"
    )
    @app_commands.describe(
        canal="Canal onde os membros enviam sugestões para o bot transformar",
        canal_aprovadas="Canal para encaminhar sugestões que forem aprovadas (opcional)"
    )
    @app_commands.check(only_bot_owner)
    async def configurar_sugestoes(
        interaction: discord.Interaction,
        canal: discord.TextChannel,
        canal_aprovadas: discord.TextChannel | None = None,
    ):
        if interaction.guild is None:
            await interaction.response.send_message("Comando apenas para servidores.", ephemeral=True)
            return

        config = get_guild_config(interaction.guild.id)
        config["channel_id"] = canal.id
        if canal_aprovadas is not None:
            config["approved_channel_id"] = canal_aprovadas.id

        save_data(DATA)

        app_txt = canal_aprovadas.mention if canal_aprovadas else "Desativado"

        embed = discord.Embed(
            title="⚙️ Sistema de Sugestões Configurado",
            description="As mensagens enviadas no canal serão transformadas automaticamente em sugestões votáveis.",
            color=0x2B2D31,
        )
        embed.add_field(name="📢 Canal de Sugestões", value=canal.mention, inline=False)
        embed.add_field(name="👑 Vereditos", value="Apenas administradores", inline=True)
        embed.add_field(name="⭐ Canal de Aprovadas", value=app_txt, inline=True)
        embed.set_footer(text="Membros podem enviar mensagens normais no canal configurado.")

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bot.listen("on_message")
    async def intercept_suggestion_message(message: discord.Message):
        if message.author.bot or message.guild is None:
            return

        config = DATA["configs"].get(str(message.guild.id), {})
        channel_id = config.get("channel_id")
        if not channel_id or message.channel.id != int(channel_id):
            return

        suggestion_text = message.content.strip()
        attachments = [
            {
                "url": attachment.url,
                "filename": attachment.filename,
                "content_type": attachment.content_type,
            }
            for attachment in message.attachments
        ]
        if not suggestion_text and not attachments:
            return

        embed = build_suggestion_embed(
            author=message.author,
            content=suggestion_text,
            status="pending",
            attachments=attachments,
        )
        view = build_vote_view(upvotes=0, downvotes=0)

        try:
            sent_message = await message.channel.send(embed=embed, view=view)
        except (discord.Forbidden, discord.HTTPException) as error:
            print(f"Não foi possível publicar sugestão no canal {message.channel.id}: {error}")
            return

        DATA["suggestions"][str(sent_message.id)] = {
            "author_id": message.author.id,
            "guild_id": message.guild.id,
            "channel_id": message.channel.id,
            "content": suggestion_text,
            "attachments": attachments,
            "upvotes": [],
            "downvotes": [],
            "status": "pending",
            "verdict_staff_id": None,
            "verdict_reason": None,
            "created_at": str(discord.utils.utcnow()),
        }
        save_data(DATA)

        try:
            await message.delete()
        except (discord.Forbidden, discord.HTTPException) as error:
            print(f"Sugestão publicada, mas a mensagem original não foi apagada: {error}")

    return configurar_sugestoes

