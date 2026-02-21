import os
import json
import random
import logging
import asyncio
from datetime import datetime, timedelta
from typing import Dict, Optional, List, Tuple

import discord
from discord.ext import commands, tasks

# ===== CONFIGURATION =====
TOKEN_FILE = "token.txt"
DATA_FILE = "economy.json"
PREFIX = ""                     # No prefix needed
STARTING_BALANCE = 1000
DAILY_AMOUNT = 200
RL_DAILY_AMOUNT = 1000
SLOTS_PAYOUTS = {
    "three_match": 3,
    "two_match": 2,
}
OWNER_IDS = [123456789012345678]  # <-- REPLACE WITH YOUR DISCORD USER ID(S)

# ===== LOGGING =====
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# ===== INTENTS =====
intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True

# ===== BOT SETUP =====
bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None, case_insensitive=True)

# ===== DATA STORAGE (JSON) =====
data_lock = asyncio.Lock()

def load_data() -> Dict:
    if not os.path.exists(DATA_FILE):
        return {"users": {}}
    try:
        with open(DATA_FILE, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        logger.warning("Data file corrupt, starting fresh.")
        return {"users": {}}

async def save_data(data: Dict):
    async with data_lock:
        temp = DATA_FILE + ".tmp"
        with open(temp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, DATA_FILE)

async def get_user_data(user_id: int) -> Dict:
    data = load_data()
    users = data.setdefault("users", {})
    uid = str(user_id)
    if uid not in users:
        users[uid] = {
            "balance": STARTING_BALANCE,
            "last_daily": None,
            "last_rl_daily": None
        }
        await save_data(data)
    return users[uid]

async def get_balance(user_id: int) -> int:
    user = await get_user_data(user_id)
    return user["balance"]

async def update_balance(user_id: int, amount: int):
    data = load_data()
    uid = str(user_id)
    user = data["users"].get(uid)
    if not user:
        user = {"balance": STARTING_BALANCE, "last_daily": None, "last_rl_daily": None}
        data["users"][uid] = user
    user["balance"] += amount
    await save_data(data)

async def set_balance(user_id: int, amount: int):
    data = load_data()
    uid = str(user_id)
    user = data["users"].get(uid)
    if not user:
        user = {"balance": STARTING_BALANCE, "last_daily": None, "last_rl_daily": None}
        data["users"][uid] = user
    user["balance"] = amount
    await save_data(data)

async def get_last_daily(user_id: int) -> Optional[datetime]:
    user = await get_user_data(user_id)
    last = user.get("last_daily")
    if last:
        return datetime.fromisoformat(last)
    return None

async def set_last_daily(user_id: int, dt: datetime):
    data = load_data()
    uid = str(user_id)
    user = data["users"].get(uid)
    if not user:
        user = {"balance": STARTING_BALANCE, "last_daily": None, "last_rl_daily": None}
        data["users"][uid] = user
    user["last_daily"] = dt.isoformat()
    await save_data(data)

async def get_last_rl_daily(user_id: int) -> Optional[datetime]:
    user = await get_user_data(user_id)
    last = user.get("last_rl_daily")
    if last:
        return datetime.fromisoformat(last)
    return None

async def set_last_rl_daily(user_id: int, dt: datetime):
    data = load_data()
    uid = str(user_id)
    user = data["users"].get(uid)
    if not user:
        user = {"balance": STARTING_BALANCE, "last_daily": None, "last_rl_daily": None}
        data["users"][uid] = user
    user["last_rl_daily"] = dt.isoformat()
    await save_data(data)

async def get_leaderboard(limit: int = 10) -> List[Tuple[int, int]]:
    data = load_data()
    users = data.get("users", {})
    items = [(int(uid), u["balance"]) for uid, u in users.items()]
    items.sort(key=lambda x: x[1], reverse=True)
    return items[:limit]

# ===== OWNER CHECK =====
def is_owner():
    async def predicate(ctx):
        return ctx.author.id in OWNER_IDS
    return commands.check(predicate)

# ===== COG: ECONOMY =====
class Economy(commands.Cog):
    """All economy related commands"""

    def __init__(self, bot):
        self.bot = bot

    async def cog_before_invoke(self, ctx):
        await get_user_data(ctx.author.id)

    @commands.command(name="balance", aliases=["bal"])
    async def balance(self, ctx, member: discord.Member = None):
        target = member or ctx.author
        bal = await get_balance(target.id)
        embed = discord.Embed(
            title=f"{target.display_name}'s Balance",
            description=f"💰 **{bal}** coins",
            color=discord.Color.green()
        )
        await ctx.send(embed=embed)

    @commands.command(name="daily")
    @commands.cooldown(1, 86400, commands.BucketType.user)
    async def daily(self, ctx):
        user_id = ctx.author.id
        last = await get_last_daily(user_id)
        now = datetime.utcnow()
        if last and (now - last) < timedelta(days=1):
            remaining = timedelta(days=1) - (now - last)
            hours, remainder = divmod(remaining.seconds, 3600)
            minutes, _ = divmod(remainder, 60)
            await ctx.send(f"You already claimed your daily! Come back in **{hours}h {minutes}m**.")
            return

        await update_balance(user_id, DAILY_AMOUNT)
        await set_last_daily(user_id, now)
        embed = discord.Embed(
            title="Daily Reward",
            description=f"You received **{DAILY_AMOUNT}** coins!",
            color=discord.Color.blue()
        )
        await ctx.send(embed=embed)

    # ========== RL GROUP (slots + daily) ==========
    @commands.group(name="rl", invoke_without_command=True)
    async def rl(self, ctx, bet: str):
        """
        Play the slot machine with a spinning animation!
        Bet can be a number or 'all' to bet your entire balance.
        Use "rl daily" for a separate 1000‑coin daily reward.
        """
        user_id = ctx.author.id
        balance = await get_balance(user_id)

        # Parse bet
        if bet.lower() == "all":
            bet_amount = balance
        else:
            try:
                bet_amount = int(bet)
            except ValueError:
                await ctx.send("❌ Bet must be a number or 'all'!")
                return

        if bet_amount <= 0:
            await ctx.send("❌ Bet must be positive!")
            return

        if bet_amount > balance:
            await ctx.send("❌ You don't have enough coins!")
            return

        symbols = ["🍒", "🍎", "🍉", "⭐", "💎"]

        # Send initial spinning message
        msg = await ctx.send("🎰 **Spinning...**")

        # Animate 4 spins
        for _ in range(4):
            s1, s2, s3 = random.choices(symbols, k=3)
            spin_text = f"🎰 **| {s1} | {s2} | {s3} |**"
            await msg.edit(content=spin_text)
            await asyncio.sleep(0.6)

        # Final result
        s1, s2, s3 = random.choices(symbols, k=3)
        result_str = f"| {s1} | {s2} | {s3} |"

        if s1 == s2 == s3:
            multiplier = SLOTS_PAYOUTS["three_match"]
            win_amount = bet_amount * multiplier
            result_msg = f"🔥 **JACKPOT!** You won **{win_amount}** coins!"
        elif s1 == s2 or s2 == s3 or s1 == s3:
            multiplier = SLOTS_PAYOUTS["two_match"]
            win_amount = bet_amount * multiplier
            result_msg = f"✨ **Nice!** You won **{win_amount}** coins!"
        else:
            win_amount = -bet_amount
            result_msg = f"💀 You lost **{bet_amount}** coins."

        await update_balance(user_id, win_amount)
        new_balance = await get_balance(user_id)

        embed = discord.Embed(
            title=f"🎰 Slot Machine – {ctx.author.display_name}",
            description=result_str,
            color=discord.Color.gold()
        )
        embed.add_field(name="Result", value=result_msg, inline=False)
        embed.add_field(name="New Balance", value=f"💰 {new_balance}", inline=True)
        embed.set_footer(text=f"Player: {ctx.author.display_name}")

        # Edit the spinning message to show the result AND ping the user
        await msg.edit(content=ctx.author.mention, embed=embed)

    @rl.command(name="daily")
    async def rl_daily(self, ctx):
        """Claim 1000 coins every day (separate from the regular daily)."""
        user_id = ctx.author.id
        last = await get_last_rl_daily(user_id)
        now = datetime.utcnow()
        if last and (now - last) < timedelta(days=1):
            remaining = timedelta(days=1) - (now - last)
            hours, remainder = divmod(remaining.seconds, 3600)
            minutes, _ = divmod(remainder, 60)
            await ctx.send(f"You already claimed your RL daily! Come back in **{hours}h {minutes}m**.")
            return

        await update_balance(user_id, RL_DAILY_AMOUNT)
        await set_last_rl_daily(user_id, now)
        embed = discord.Embed(
            title="🎰 RL Daily Reward",
            description=f"You received **{RL_DAILY_AMOUNT}** coins!",
            color=discord.Color.gold()
        )
        # Ping the user in the message content
        await ctx.send(content=ctx.author.mention, embed=embed)

    # ========== CAMBODIAN GUESSING GAME (ចាក់ខ្លាឃ្លោក) ==========
    @commands.command(name="guess", aliases=["choose"])
    async def guess(self, ctx, bet: int):
        """
        Play the Cambodian guessing game ចាក់ខ្លាឃ្លោក.
        Bet an amount, then choose a symbol by reaction.
        Three dice are rolled; payouts based on matches: 1×, 2×, 3×.
        You have 60 seconds to choose.
        """
        if bet <= 0:
            await ctx.send("❌ Bet must be positive!")
            return

        user_id = ctx.author.id
        balance = await get_balance(user_id)

        if bet > balance:
            await ctx.send("❌ You don't have enough coins!")
            return

        # Deduct bet immediately
        await update_balance(user_id, -bet)
        new_balance = await get_balance(user_id)

        # Symbols: emoji -> Khmer name
        symbols_map = {
            "🐔": "មាន់",   # chicken
            "🐟": "ត្រី",    # fish
            "🦀": "ក្តាម",   # crab
            "🥒": "ឃ្លោក",   # gourd (using cucumber emoji)
            "🐯": "ខ្លា",    # tiger
            "🦞": "បង្កង"    # lobster
        }
        symbols = list(symbols_map.keys())

        # Initial embed
        embed = discord.Embed(
            title="ល្បែងចាក់ខ្លាឃ្លោគ",
            description=(
                f"**Bet Amount:** 🎲 {bet}\n"
                f"**Your Balance:** 💰 {new_balance}\n\n"
                "Choose your symbol by reacting below!\n"
                "(ជ្រើសរើសសញ្ញារបស់អ្នកដោយប្រតិកម្មខាងក្រោម!)"
            ),
            color=discord.Color.blue()
        )
        symbol_list = "\n".join([f"{emoji} – {name}" for emoji, name in symbols_map.items()])
        embed.add_field(name="Available Symbols", value=symbol_list, inline=False)
        embed.add_field(name="Game Mode", value="🐍 Player vs AI", inline=False)
        embed.add_field(name="Payouts", value="1 match: 1x\n2 matches: 2x\n3 matches: 3x", inline=False)
        embed.set_footer(text="You have 60 seconds to choose! (អ្នកមានពេល 60 វិនាទី)")

        msg = await ctx.send(embed=embed)

        # Add reactions
        for sym in symbols:
            await msg.add_reaction(sym)

        # Wait for user's reaction
        def check(reaction, user):
            return (user == ctx.author and
                    reaction.message.id == msg.id and
                    str(reaction.emoji) in symbols)

        try:
            reaction, user = await self.bot.wait_for('reaction_add', timeout=60.0, check=check)
        except asyncio.TimeoutError:
            # Refund bet
            await update_balance(user_id, bet)
            await ctx.send("⏰ Time's up! Your bet has been refunded. (ពេលវេលាអស់! ប្រាក់ភ្នាល់ត្រូវបានប្រគល់ជូនវិញ)")
            return

        chosen = str(reaction.emoji)
        chosen_name = symbols_map[chosen]

        # Remove the user's reaction (cleanup)
        try:
            await msg.remove_reaction(chosen, ctx.author)
        except:
            pass

        # Roll three dice
        dice = random.choices(symbols, k=3)
        matches = dice.count(chosen)
        multiplier = matches  # 0,1,2,3
        win_amount = bet * multiplier

        if win_amount > 0:
            await update_balance(user_id, win_amount)
            result_text = f"អ្នកឈ្នះ **{win_amount}** ប្រាក់! ({matches} ត្រូវ - {multiplier}x payout)"
        else:
            result_text = f"អ្នកចាញ់ **{bet}** ប្រាក់។ (No matches)"

        new_balance_final = await get_balance(user_id)

        # Result embed with user mention
        result_embed = discord.Embed(
            title=f"Game Results – {ctx.author.display_name}",
            color=discord.Color.gold() if win_amount > 0 else discord.Color.red()
        )
        result_embed.add_field(name="Your Choice", value=f"{chosen} {chosen_name}", inline=True)
        dice_display = " ".join([f"{d} {symbols_map[d]}" for d in dice])
        result_embed.add_field(name="Dice Rolled", value=dice_display, inline=True)
        result_embed.add_field(name="Bet Amount", value=str(bet), inline=True)
        result_embed.add_field(name="You Won", value=str(win_amount), inline=True)
        result_embed.add_field(name="New Balance", value=f"💰 {new_balance_final}", inline=True)
        result_embed.set_footer(text=f"{matches} match(es) - {multiplier}x payout! | Player: {ctx.author.display_name}")

        # Send the result with a ping
        await ctx.send(content=ctx.author.mention, embed=result_embed)

    # ========== OWNER COMMAND: ADD MONEY ==========
    @commands.command(name="addmoney")
    @is_owner()
    async def addmoney(self, ctx, member: discord.Member, amount: int):
        """[Owner only] Add money to a member's balance."""
        if amount <= 0:
            await ctx.send("❌ Amount must be positive!")
            return

        await update_balance(member.id, amount)
        new_bal = await get_balance(member.id)
        embed = discord.Embed(
            title="💰 Money Added",
            description=f"Added **{amount}** coins to {member.mention}.\nNew balance: **{new_bal}**",
            color=discord.Color.green()
        )
        await ctx.send(embed=embed)

    # ========== OTHER COMMANDS ==========
    @commands.command(name="transfer", aliases=["give"])
    async def transfer(self, ctx, member: discord.Member, amount: int):
        if amount <= 0:
            await ctx.send("❌ Amount must be positive!")
            return
        if member == ctx.author:
            await ctx.send("❌ You cannot transfer to yourself!")
            return

        sender_id = ctx.author.id
        sender_bal = await get_balance(sender_id)
        if amount > sender_bal:
            await ctx.send("❌ You don't have enough coins!")
            return

        await update_balance(sender_id, -amount)
        await update_balance(member.id, amount)

        embed = discord.Embed(
            title="Transfer Successful",
            description=f"✅ You gave **{amount}** coins to {member.mention}",
            color=discord.Color.green()
        )
        await ctx.send(embed=embed)

    @commands.command(name="leaderboard", aliases=["lb"])
    async def leaderboard(self, ctx, limit: int = 10):
        if limit < 1 or limit > 50:
            limit = 10

        top = await get_leaderboard(limit)
        if not top:
            await ctx.send("No users yet!")
            return

        description = ""
        for idx, (user_id, bal) in enumerate(top, start=1):
            user = self.bot.get_user(user_id)
            name = user.display_name if user else f"Unknown ({user_id})"
            description += f"**{idx}.** {name} – 💰 {bal}\n"

        embed = discord.Embed(
            title="🏆 Leaderboard",
            description=description,
            color=discord.Color.orange()
        )
        await ctx.send(embed=embed)

    @commands.command(name="ping")
    async def ping(self, ctx):
        await ctx.send(f"Pong! 🏓 Latency: {round(self.bot.latency * 1000)}ms")

# ===== ERROR HANDLING =====
@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"❌ Missing argument: `{error.param.name}`")
    elif isinstance(error, commands.BadArgument):
        await ctx.send("❌ Invalid argument type.")
    elif isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ Command on cooldown. Try again in {error.retry_after:.1f}s.")
    elif isinstance(error, commands.CheckFailure):
        await ctx.send("❌ You do not have permission to use this command.")
    else:
        logger.error(f"Unhandled error: {error}")
        await ctx.send("An unexpected error occurred. The developers have been notified.")

# ===== ON READY =====
@bot.event
async def on_ready():
    logger.info(f"Logged in as {bot.user} (ID: {bot.user.id})")
    logger.info("------")

# ===== LOAD COGS =====
async def load_extensions():
    await bot.add_cog(Economy(bot))

# ===== MAIN =====
async def main():
    await load_extensions()
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        try:
            with open("token.txt", "r") as f:
                token = f.read().strip()
        except FileNotFoundError:
            logger.error("No token found! Set DISCORD_TOKEN environment variable or create token.txt")
            return
    await bot.start(token)

if __name__ == "__main__":
    asyncio.run(main())