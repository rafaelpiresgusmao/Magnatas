"""Roleta diária de cargos e coins com loja de recompensas."""

import asyncio
import json
import os
import random
from urllib.parse import urlparse

import discord
from discord import app_commands


CONFIG_FILE = "roleta.json"


def default_data() -> dict:
    return {"configs": {}, "members": {}}


def load_data() -> dict:
    if not os.path.exists(CONFIG_FILE):
        return default_data()
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            data.setdefault("configs", {})
            data.setdefault("members", {})
            return data
    except (json.JSONDecodeError, OSError):
        return default_data()


def save_data():
    with open(CONFIG_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


def default_guild_config() -> dict:
    return {
        "channel_id": None,
        "message_id": None,
        "role_prizes": {},
        "shop": {},
        "embed_title": "🎡 Roleta diária",
        "embed_description": (
            "Membros podem girar uma vez por dia. Administradores podem girar "
            "quantas vezes quiserem para testar."
        ),
        "embed_color": 0xE67E22,
        "gif_url": "",
    }


DATA = load_data()
_LOCKS: dict[tuple[int, int], asyncio.Lock] = {}


def get_guild_config(guild_id: int) -> dict:
    key = str(guild_id)
    config = DATA["configs"].setdefault(key, default_guild_config())
    for name, value in default_guild_config().items():
        config.setdefault(name, value)
    return config


def get_member_data(guild_id: int, member_id: int) -> dict:
    guild_members = DATA["members"].setdefault(str(guild_id), {})
    return guild_members.setdefault(str(member_id), {"coins": 0, "last_spin": None})


def get_lock(guild_id: int, member_id: int) -> asyncio.Lock:
    key = (guild_id, member_id)
    if key not in _LOCKS:
        _LOCKS[key] = asyncio.Lock()
    return _LOCKS[key]


async def send_member_balance(interaction: discord.Interaction):
    guild = interaction.guild
    if guild is None:
        await send_ephemeral(
            interaction,
            "O saldo só pode ser consultado dentro de um servidor.",
        )
        return

    async with get_lock(guild.id, interaction.user.id):
        balance = int(get_member_data(guild.id, interaction.user.id).get("coins", 0))
    await send_ephemeral(
        interaction,
        f"Seu saldo é **{balance:,} coins**.".replace(",", "."),
    )


async def restore_roulette_controls(interaction: discord.Interaction):
    message = interaction.message
    if message is None:
        return
    try:
        await message.edit(view=RouletteView())
    except (discord.Forbidden, discord.HTTPException) as error:
        print(
            f"Não foi possível restaurar os botões da roleta "
            f"(mensagem {message.id}): {error}"
        )


async def defer_ephemeral(
    interaction: discord.Interaction,
    *,
    thinking: bool = True,
) -> bool | None:
    if interaction.response.is_done():
        return False
    try:
        await interaction.response.defer(ephemeral=True, thinking=thinking)
    except discord.InteractionResponded:
        return False
    except discord.NotFound as error:
        if error.code != 10062:
            raise
        print(f"Interação da roleta expirada antes da resposta: {interaction.id}")
        return None
    except discord.HTTPException as error:
        if error.code == 10062:
            print(
                "A interação da roleta expirou antes de ser reconhecida "
                f"(usuário {interaction.user.id}, interação {interaction.id}). "
                "A ação foi cancelada."
            )
            return False
        if error.code != 40060:
            raise
        print(
            "A interação da roleta já foi reconhecida por outra resposta "
            f"(usuário {interaction.user.id}, interação {interaction.id}). "
            "A ação duplicada foi cancelada."
        )
        return False
    return True


async def send_ephemeral(
    interaction: discord.Interaction,
    content: str,
    *,
    view: discord.ui.View | None = None,
    deferred: bool = False,
    remove_view: bool = False,
):
    response_kwargs = {"ephemeral": True}
    edit_kwargs = {}
    if view is not None:
        response_kwargs["view"] = view
        edit_kwargs["view"] = view
    elif remove_view:
        edit_kwargs["view"] = None
    try:
        if deferred:
            await interaction.edit_original_response(content=content, **edit_kwargs)
            return
        if interaction.response.is_done():
            await interaction.followup.send(content, **response_kwargs)
            return
        try:
            await interaction.response.send_message(content, **response_kwargs)
        except discord.InteractionResponded:
            await interaction.followup.send(content, **response_kwargs)
        except discord.HTTPException as error:
            if error.code != 40060:
                raise
            await interaction.followup.send(content, **response_kwargs)
    except discord.NotFound as error:
        if error.code != 10062:
            raise
        print(
            "A interação da roleta expirou antes do envio da resposta "
            f"(usuário {interaction.user.id}, interação {interaction.id})."
        )


def total_chance(config: dict) -> float:
    return sum(float(chance) for chance in config["role_prizes"].values())


def roulette_embed(guild: discord.Guild) -> discord.Embed:
    config = get_guild_config(guild.id)
    embed = discord.Embed(
        title=config["embed_title"],
        description=config["embed_description"],
        color=int(config["embed_color"]),
    )
    gif_url = str(config.get("gif_url", "")).strip()
    if gif_url:
        embed.set_image(url=gif_url)
    prizes = []
    for role_id, chance in config["role_prizes"].items():
        role = guild.get_role(int(role_id))
        if role is not None and float(chance) > 0:
            prizes.append(f"{role.mention} · {float(chance):g}%")
    prizes.append("🪙 100 coins sempre que nenhum cargo for entregue")
    embed.add_field(
        name="Prêmios",
        value="\n".join(prizes[:20]) if prizes else "Nenhum prêmio configurado.",
        inline=False,
    )

    shop_lines = []
    for role_id, price in sorted(
        config["shop"].items(), key=lambda item: int(item[1])
    ):
        role = guild.get_role(int(role_id))
        if role is not None:
            shop_lines.append(f"{role.mention} · {int(price)} coins")
    embed.add_field(
        name="Loja",
        value="\n".join(shop_lines[:10]) if shop_lines else "Loja sem cargos disponíveis.",
        inline=False,
    )
    embed.set_footer(text="Use os botões para girar, consultar saldo ou abrir a loja.")
    return embed


async def refresh_panel(guild: discord.Guild, config: dict) -> bool:
    channel_id = config.get("channel_id")
    message_id = config.get("message_id")
    if not channel_id or not message_id:
        print(f"Painel da roleta sem canal ou mensagem configurados no servidor {guild.id}.")
        return False
    channel = guild.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await guild.fetch_channel(int(channel_id))
        except discord.NotFound:
            print(
                f"Canal salvo para o painel da roleta não existe mais "
                f"(servidor {guild.id}, canal {channel_id})."
            )
            return False
        except discord.Forbidden as error:
            print(
                f"Sem permissão para buscar o canal do painel da roleta "
                f"(servidor {guild.id}, canal {channel_id}): {error}"
            )
            return False
        except discord.HTTPException as error:
            print(
                f"Falha ao buscar o canal do painel da roleta "
                f"(servidor {guild.id}, canal {channel_id}): {error}"
            )
            return False
    if not isinstance(channel, discord.TextChannel):
        print(
            f"O canal salvo para o painel da roleta não é um canal de texto "
            f"(servidor {guild.id}, canal {channel_id})."
        )
        return False
    try:
        message = await channel.fetch_message(int(message_id))
        await message.edit(embed=roulette_embed(guild), view=RouletteView())
    except discord.NotFound:
        print(
            f"Mensagem salva do painel da roleta não existe mais "
            f"(servidor {guild.id}, canal {channel_id}, mensagem {message_id})."
        )
        return False
    except discord.Forbidden as error:
        print(
            f"Sem permissão para restaurar o painel da roleta "
            f"(servidor {guild.id}, canal {channel_id}, mensagem {message_id}): "
            f"{error}"
        )
        return False
    except discord.HTTPException as error:
        print(
            f"Falha ao restaurar o painel da roleta "
            f"(servidor {guild.id}, canal {channel_id}, mensagem {message_id}): "
            f"{error}"
        )
        return False
    return True


async def handle_spin(interaction: discord.Interaction):
    if interaction.response.is_done():
        print(
            "O giro foi cancelado porque a interação já tinha sido respondida "
            f"(usuário {interaction.user.id}, interação {interaction.id})."
        )
        return
    deferred = await defer_ephemeral(interaction)
    if not deferred:
        return
    guild = interaction.guild
    member = interaction.user
    if guild is None or not isinstance(member, discord.Member):
        await send_ephemeral(
            interaction,
            "A roleta só pode ser usada dentro de um servidor.",
            deferred=deferred,
        )
        return

    async with get_lock(guild.id, member.id):
        state = get_member_data(guild.id, member.id)
        today = discord.utils.utcnow().date().isoformat()
        is_admin = (
            member.guild_permissions.administrator
            or member.id == guild.owner_id
            or await interaction.client.is_owner(member)
        )
        if not is_admin and state.get("last_spin") == today:
            await send_ephemeral(
                interaction,
                "Você já girou hoje. Volte amanhã!",
                deferred=deferred,
            )
            return

        config = get_guild_config(guild.id)
        draw = random.random() * 100
        cumulative = 0.0
        reward_role = None
        for role_id, chance in config["role_prizes"].items():
            cumulative += float(chance)
            if draw < cumulative:
                reward_role = guild.get_role(int(role_id))
                break

        role_awarded = False
        if reward_role is not None:
            if reward_role not in member.roles and reward_role.is_assignable():
                try:
                    await member.add_roles(reward_role, reason="Prêmio da roleta diária")
                except (discord.Forbidden, discord.HTTPException):
                    pass
                else:
                    role_awarded = True

        if role_awarded:
            result = f"Parabéns! Você ganhou o cargo {reward_role.mention}."
        else:
            state["coins"] = int(state.get("coins", 0)) + 100
            result = "Nenhum cargo foi entregue; você recebeu **100 coins**!"

        if not is_admin:
            state["last_spin"] = today
        save_data()
        balance = int(state.get("coins", 0))

    await send_ephemeral(
        interaction,
        f"{result}\nSeu saldo: **{balance} coins**.",
        deferred=deferred,
    )


class ShopRoleSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild):
        config = get_guild_config(guild.id)
        options = []
        for role_id, price in sorted(
            config["shop"].items(), key=lambda item: int(item[1])
        ):
            role = guild.get_role(int(role_id))
            if role is not None and role.is_assignable():
                options.append(
                    discord.SelectOption(
                        label=role.name[:100],
                        description=f"{int(price)} coins",
                        value=str(role.id),
                    )
                )
            if len(options) == 25:
                break
        super().__init__(
            placeholder="Escolha um cargo para trocar por coins",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        source_is_ephemeral = (
            interaction.message is not None and interaction.message.flags.ephemeral
        )
        deferred = await defer_ephemeral(
            interaction,
            thinking=not source_is_ephemeral,
        )
        if not deferred:
            return

        async def respond(content: str):
            await send_ephemeral(
                interaction,
                content,
                deferred=deferred,
                remove_view=source_is_ephemeral,
            )

        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await respond("A loja só pode ser usada dentro de um servidor.")
            return

        role_id = int(self.values[0])
        async with get_lock(guild.id, member.id):
            config = get_guild_config(guild.id)
            price = config["shop"].get(str(role_id))
            role = guild.get_role(role_id)
            state = get_member_data(guild.id, member.id)
            if price is None or role is None or not role.is_assignable():
                await respond("Este item não está mais disponível.")
                return
            if role in member.roles:
                await respond("Você já possui esse cargo.")
                return
            if int(state.get("coins", 0)) < int(price):
                await respond(
                    f"Saldo insuficiente. Você tem {int(state.get('coins', 0))} coins; "
                    f"este cargo custa {int(price)}."
                )
                return
            try:
                await member.add_roles(role, reason="Troca de coins na loja da roleta")
            except (discord.Forbidden, discord.HTTPException):
                await respond("Não consegui entregar esse cargo. Avise a equipe.")
                return
            state["coins"] = int(state.get("coins", 0)) - int(price)
            save_data()
            balance = state["coins"]

        await respond(
            f"Você trocou {int(price)} coins pelo cargo {role.mention}. "
            f"Saldo restante: **{balance} coins**."
        )


class ShopView(discord.ui.View):
    def __init__(self, guild: discord.Guild):
        super().__init__(timeout=120)
        self.add_item(ShopRoleSelect(guild))


class RouletteView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Girar", emoji="🎡", style=discord.ButtonStyle.primary,
        custom_id="roleta:girar",
    )
    async def spin(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await handle_spin(interaction)
        finally:
            await restore_roulette_controls(interaction)

    @discord.ui.button(
        label="Loja", emoji="🛒", style=discord.ButtonStyle.success,
        custom_id="roleta:loja",
    )
    async def shop(self, interaction: discord.Interaction, button: discord.ui.Button):
        deferred = await defer_ephemeral(interaction)
        if not deferred:
            return

        if interaction.guild is None:
            await send_ephemeral(
                interaction,
                "A loja só pode ser usada dentro de um servidor.",
                deferred=True,
            )
            return
        config = get_guild_config(interaction.guild.id)
        available_roles = [
            interaction.guild.get_role(int(role_id))
            for role_id in config["shop"]
        ]
        if not any(role is not None and role.is_assignable() for role in available_roles):
            await send_ephemeral(
                interaction,
                "A loja ainda não tem cargos disponíveis para resgate.",
                deferred=True,
            )
            return
        await send_ephemeral(
            interaction,
            "Escolha o cargo que deseja resgatar:",
            view=ShopView(interaction.guild),
            deferred=True,
        )

    @discord.ui.button(
        label="Meu saldo", emoji="🪙", style=discord.ButtonStyle.secondary,
        custom_id="roleta:saldo",
    )
    async def balance(self, interaction: discord.Interaction, button: discord.ui.Button):
        await send_member_balance(interaction)


class TransferConfirmationView(discord.ui.View):
    def __init__(
        self,
        guild_id: int,
        sender_id: int,
        recipient_id: int,
        recipient_name: str,
        amount: int,
    ):
        super().__init__(timeout=120)
        self.guild_id = guild_id
        self.sender_id = sender_id
        self.recipient_id = recipient_id
        self.recipient_name = recipient_name
        self.amount = amount
        self.finished = False

    def belongs_to_sender(self, interaction: discord.Interaction) -> bool:
        return (
            interaction.guild is not None
            and interaction.guild.id == self.guild_id
            and interaction.user.id == self.sender_id
        )

    @discord.ui.button(
        label="Confirmar transferência",
        style=discord.ButtonStyle.success,
        emoji="✅",
    )
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.belongs_to_sender(interaction):
            await send_ephemeral(
                interaction, "Somente quem iniciou a transferência pode confirmá-la."
            )
            return
        if self.finished:
            await send_ephemeral(interaction, "Esta transferência já foi finalizada.")
            return

        deferred = await defer_ephemeral(interaction)
        if deferred is None:
            return
        self.finished = True
        first_id, second_id = sorted((self.sender_id, self.recipient_id))
        async with get_lock(self.guild_id, first_id):
            async with get_lock(self.guild_id, second_id):
                sender_data = get_member_data(self.guild_id, self.sender_id)
                recipient_data = get_member_data(self.guild_id, self.recipient_id)
                sender_balance = int(sender_data.get("coins", 0))
                if sender_balance < self.amount:
                    await send_ephemeral(
                        interaction,
                        f"Saldo insuficiente para confirmar. Você tem "
                        f"{sender_balance} coins.",
                        deferred=deferred,
                    )
                    return

                sender_data["coins"] = sender_balance - self.amount
                recipient_data["coins"] = (
                    int(recipient_data.get("coins", 0)) + self.amount
                )
                save_data()
                remaining_balance = sender_data["coins"]

        await send_ephemeral(
            interaction,
            f"Transferidos **{self.amount} coins** para **{self.recipient_name}**. "
            f"Seu saldo restante: **{remaining_balance} coins**.",
            deferred=deferred,
        )

    @discord.ui.button(
        label="Cancelar",
        style=discord.ButtonStyle.danger,
        emoji="❌",
    )
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.belongs_to_sender(interaction):
            await send_ephemeral(
                interaction, "Somente quem iniciou a transferência pode cancelá-la."
            )
            return
        if self.finished:
            await send_ephemeral(interaction, "Esta transferência já foi finalizada.")
            return

        deferred = await defer_ephemeral(interaction)
        if deferred is None:
            return
        self.finished = True
        await send_ephemeral(
            interaction,
            "Transferência cancelada. Nenhum coin foi transferido.",
            deferred=deferred,
        )


def setup(bot, only_bot_owner):
    @bot.tree.command(
        name="saldo",
        description="Consulta quantos coins você possui",
    )
    async def saldo(interaction: discord.Interaction):
        await send_member_balance(interaction)

    @bot.tree.command(
        name="transferir-coins",
        description="Transfere seus coins para outro membro",
    )
    @app_commands.describe(
        destinatario="Membro que receberá os coins",
        quantidade="Quantidade de coins a transferir",
    )
    async def transferir_coins(
        interaction: discord.Interaction,
        destinatario: discord.Member,
        quantidade: app_commands.Range[int, 1, 2147483647],
    ):
        try:
            deferred = await defer_ephemeral(interaction)
        except discord.NotFound as error:
            if error.code != 10062:
                raise
            print(
                "A interação de /transferir-coins expirou antes de ser "
                f"reconhecida (usuário {interaction.user.id}). Nenhum coin foi alterado."
            )
            return

        guild = interaction.guild
        remetente = interaction.user
        if guild is None or not isinstance(remetente, discord.Member):
            await send_ephemeral(
                interaction,
                "Este comando só pode ser usado dentro de um servidor.",
                deferred=deferred,
            )
            return
        if destinatario.id == remetente.id:
            await send_ephemeral(
                interaction,
                "Você não pode transferir coins para si mesmo.",
                deferred=deferred,
            )
            return

        primeiro_id, segundo_id = sorted((remetente.id, destinatario.id))
        async with get_lock(guild.id, primeiro_id):
            async with get_lock(guild.id, segundo_id):
                saldo_remetente = get_member_data(guild.id, remetente.id)
                saldo_atual = int(saldo_remetente.get("coins", 0))
                if saldo_atual < quantidade:
                    await send_ephemeral(
                        interaction,
                        f"Saldo insuficiente. Você tem {saldo_atual} coins.",
                        deferred=deferred,
                    )
                    return

        view = TransferConfirmationView(
            guild.id,
            remetente.id,
            destinatario.id,
            destinatario.display_name,
            quantidade,
        )
        await send_ephemeral(
            interaction,
            f"Você tem certeza que deseja transferir **{quantidade} coins** "
            f"para **{destinatario.display_name}** ({destinatario.mention})?",
            view=view,
            deferred=deferred,
        )

    @bot.tree.command(name="roleta-painel", description="Publica ou atualiza o painel da roleta")
    async def roleta_painel(
        interaction: discord.Interaction, canal: discord.TextChannel
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.", ephemeral=True
            )
            return
        deferred = await defer_ephemeral(interaction)
        if not await only_bot_owner(interaction):
            await send_ephemeral(
                interaction,
                "Você não tem permissão para usar este comando.",
                deferred=deferred,
            )
            return
        config = get_guild_config(interaction.guild.id)
        panel_message = None
        if config["channel_id"] == canal.id and config["message_id"]:
            try:
                panel_message = await canal.fetch_message(int(config["message_id"]))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                panel_message = None
        embed = roulette_embed(interaction.guild)
        if panel_message is None:
            panel_message = await canal.send(embed=embed, view=RouletteView())
        else:
            await panel_message.edit(embed=embed, view=RouletteView())
        config["channel_id"] = canal.id
        config["message_id"] = panel_message.id
        save_data()
        await send_ephemeral(
            interaction,
            f"Painel da roleta publicado em {canal.mention}.",
            deferred=deferred,
        )

    @bot.tree.command(name="roleta-embed", description="Personaliza a embed do painel da roleta")
    @app_commands.describe(
        titulo="Título da embed (até 256 caracteres)",
        descricao="Descrição da embed (até 4096 caracteres)",
        cor="Cor hexadecimal, com ou sem #, por exemplo #E67E22",
        imagem_url="Link direto para uma imagem PNG ou GIF",
        remover_gif="Marque para retirar a imagem atual",
        redefinir="Marque para restaurar título, descrição, cor e GIF padrão",
    )
    @app_commands.check(only_bot_owner)
    async def roleta_embed(
        interaction: discord.Interaction,
        titulo: str | None = None,
        descricao: str | None = None,
        cor: str | None = None,
        imagem_url: str | None = None,
        remover_gif: bool = False,
        redefinir: bool = False,
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.", ephemeral=True
            )
            return
        if not redefinir and all(
            value is None for value in (titulo, descricao, cor, imagem_url)
        ) and not remover_gif:
            await interaction.response.send_message(
                "Informe ao menos uma opção para alterar ou marque redefinir.",
                ephemeral=True,
            )
            return
        if titulo is not None and (not titulo.strip() or len(titulo) > 256):
            await interaction.response.send_message(
                "O título deve ter entre 1 e 256 caracteres.", ephemeral=True
            )
            return
        if descricao is not None and len(descricao) > 4096:
            await interaction.response.send_message(
                "A descrição deve ter no máximo 4096 caracteres.", ephemeral=True
            )
            return

        parsed_color = None
        if cor is not None:
            cleaned_color = cor.strip().removeprefix("#")
            if len(cleaned_color) != 6:
                await interaction.response.send_message(
                    "Informe a cor com seis dígitos hexadecimais, como #E67E22.",
                    ephemeral=True,
                )
                return
            try:
                parsed_color = int(cleaned_color, 16)
            except ValueError:
                await interaction.response.send_message(
                    "A cor informada não é hexadecimal válido.", ephemeral=True
                )
                return

        normalized_image = None
        if imagem_url is not None:
            parsed_url = urlparse(imagem_url.strip())
            if (
                parsed_url.scheme not in ("http", "https")
                or not parsed_url.netloc
                or not parsed_url.path.lower().endswith((".png", ".gif"))
            ):
                await interaction.response.send_message(
                    "Use um link direto de imagem terminado em .png ou .gif.", ephemeral=True
                )
                return
            normalized_image = imagem_url.strip()

        config = get_guild_config(interaction.guild.id)
        if redefinir:
            defaults = default_guild_config()
            for key in ("embed_title", "embed_description", "embed_color", "gif_url"):
                config[key] = defaults[key]
        else:
            if titulo is not None:
                config["embed_title"] = titulo.strip()
            if descricao is not None:
                config["embed_description"] = descricao
            if parsed_color is not None:
                config["embed_color"] = parsed_color
            if normalized_image is not None:
                config["gif_url"] = normalized_image
            elif remover_gif:
                config["gif_url"] = ""

        save_data()
        deferred = await defer_ephemeral(interaction)
        updated = await refresh_panel(interaction.guild, config)
        message = (
            "Configuração salva e painel atualizado."
            if updated
            else "Configuração salva. Publique o painel com /roleta-painel para exibir as alterações."
        )
        await send_ephemeral(interaction, message, deferred=deferred)

    @bot.tree.command(name="roleta-cargo", description="Configura a chance de um cargo na roleta")
    @app_commands.describe(
        cargo="Cargo que poderá sair; use 0 para remover da roleta",
        porcentagem="Chance percentual entre 0 e 100",
    )
    @app_commands.check(only_bot_owner)
    async def roleta_cargo(
        interaction: discord.Interaction,
        cargo: discord.Role,
        porcentagem: app_commands.Range[float, 0, 100],
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.", ephemeral=True
            )
            return
        config = get_guild_config(interaction.guild.id)
        role_key = str(cargo.id)
        previous = float(config["role_prizes"].get(role_key, 0))
        new_total = total_chance(config) - previous + porcentagem
        if new_total > 100:
            await interaction.response.send_message(
                f"A soma das chances ficaria em {new_total:g}%. O limite é 100%.",
                ephemeral=True,
            )
            return
        if porcentagem == 0:
            config["role_prizes"].pop(role_key, None)
            confirmation = f"O cargo {cargo.mention} foi removido dos prêmios da roleta."
        else:
            config["role_prizes"][role_key] = porcentagem
            confirmation = f"Chance de {cargo.mention} configurada em {porcentagem:g}%."
        save_data()
        await interaction.response.send_message(confirmation, ephemeral=True)

    @bot.tree.command(name="roleta-loja-adicionar", description="Adiciona um cargo à loja da roleta")
    @app_commands.describe(cargo="Cargo que poderá ser comprado", preco="Preço em coins")
    @app_commands.check(only_bot_owner)
    async def roleta_loja_adicionar(
        interaction: discord.Interaction,
        cargo: discord.Role,
        preco: app_commands.Range[int, 1, 2147483647],
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.", ephemeral=True
            )
            return
        if not cargo.is_assignable():
            await interaction.response.send_message(
                "O bot precisa ter permissão e hierarquia para entregar esse cargo.",
                ephemeral=True,
            )
            return
        config = get_guild_config(interaction.guild.id)
        config["shop"][str(cargo.id)] = preco
        save_data()
        await interaction.response.send_message(
            f"{cargo.mention} adicionado à loja por **{preco} coins**.", ephemeral=True
        )

    @bot.tree.command(name="roleta-loja-remover", description="Remove um cargo da loja da roleta")
    @app_commands.check(only_bot_owner)
    async def roleta_loja_remover(
        interaction: discord.Interaction, cargo: discord.Role
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.", ephemeral=True
            )
            return
        config = get_guild_config(interaction.guild.id)
        if config["shop"].pop(str(cargo.id), None) is None:
            await interaction.response.send_message(
                "Esse cargo não está cadastrado na loja.", ephemeral=True
            )
            return
        save_data()
        await interaction.response.send_message(
            f"{cargo.mention} removido da loja.", ephemeral=True
        )

    @bot.tree.command(
        name="roleta-remover-cargo",
        description="Remove um cargo dos prêmios da roleta e da loja",
    )
    @app_commands.check(only_bot_owner)
    async def roleta_remover_cargo(
        interaction: discord.Interaction, cargo: discord.Role
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.", ephemeral=True
            )
            return
        config = get_guild_config(interaction.guild.id)
        role_key = str(cargo.id)
        removed_from = []
        if config["role_prizes"].pop(role_key, None) is not None:
            removed_from.append("prêmios da roleta")
        if config["shop"].pop(role_key, None) is not None:
            removed_from.append("loja")
        if not removed_from:
            await interaction.response.send_message(
                f"{cargo.mention} não está configurado na roleta nem na loja.",
                ephemeral=True,
            )
            return

        save_data()
        deferred = await defer_ephemeral(interaction)
        updated = await refresh_panel(interaction.guild, config)
        destinations = " e ".join(removed_from)
        message = f"{cargo.mention} removido de {destinations}."
        if updated:
            message += " Painel atualizado."
        await send_ephemeral(interaction, message, deferred=deferred)

    return {
        "transferir_coins": transferir_coins,
        "roleta_painel": roleta_painel,
        "roleta_embed": roleta_embed,
        "roleta_cargo": roleta_cargo,
        "roleta_loja_adicionar": roleta_loja_adicionar,
        "roleta_loja_remover": roleta_loja_remover,
        "roleta_remover_cargo": roleta_remover_cargo,
    }