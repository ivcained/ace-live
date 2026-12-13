# Musical Moment — Farcaster miniapp

One photo of the moment plus your recent casts, and twenty seconds later the room
sings back at you. Then you post it.

This folder is the client. The work happens in `../server` on a machine with the
ACE engine; the miniapp only sends six numbers, a name and a list of casts.

## What is real today

- Camera capture, and the photo is read **on the phone**: brightness, colour
  warmth and movement come from a canvas. No image is uploaded anywhere.
- The libretto is written from those numbers plus the last casts, and rendered by
  ACE into a real song.
- The finished audio plays in the page and `Post it to Farcaster` calls
  `composeCast` with the audio as the embed.
- Payment is priced per musical and verified on Base before a render starts.

## What is not proven yet

1. **Camera inside the Warpcast webview.** `getUserMedia` works in a plain mobile
   browser; whether the Farcaster client grants it is a host decision and has to
   be tested on a phone. If it is refused, the fallback is a photo picker.
2. **A public render host.** The audio URL has to be HTTPS and reachable by
   Farcaster's crawler. This Mac is not. See "Deploy" below.
3. **A real payment.** The verifier reads Base and matches recipient, contract
   and exact amount; it has only been exercised against an unpaid order, which
   correctly stays `pending`.
4. **The manifest signature.** Only the account owner's phone can produce it.

## Deploy

```sh
# 1. a host with the engine (GPU box, or this Mac behind a tunnel for testing)
export PAY_TO=0x...            # your Base address, USDC lands here
export PRICE_USD=0.25          # what a musical costs
export SURP_COST_USD=0.01      # what the libretto costs us, shown to the user
export LYRICS_URL=https://api.surplusintelligence.ai/v1/chat/completions
export LYRICS_KEY=...          # Surp key; without it lyrics are written locally
export LYRICS_MODEL=surp/best-chat
./run.sh
```

```sh
# 2. the miniapp needs its own HTTPS origin, and its assets
#    /card.png  1200x630 embed poster
#    /icon.png  1024x1024 square
```

```sh
# 3. the manifest, unsigned first, then signed by your phone
#    serve at https://<domain>/.well-known/farcaster.json
```

```json
{
  "accountAssociation": { "header": "", "payload": "", "signature": "" },
  "miniapp": {
    "version": "1",
    "name": "Musical Moment",
    "homeUrl": "https://musical.example/",
    "iconUrl": "https://musical.example/icon.png",
    "splashImageUrl": "https://musical.example/icon.png",
    "splashBackgroundColor": "#0b0c0e"
  }
}
```

Then: Manifest Tool → Fetch → Generate account association → scan with Warpcast →
paste the three signed fields → Reverify → Submit.

## Pricing

| | |
| --- | --- |
| Surp libretto (700 tokens, `surp/best-chat`) | $0.01 |
| Render, 60 s movement on an M5 Air | ~90-120 s of machine time |
| Charged to the user | `PRICE_USD`, default $0.25 |

The libretto is rounding error; the render is the cost. Price the render, pass the
libretto through at cost, and the margin is whatever the render host costs you.

Payment is a USDC transfer on Base to `PAY_TO` for the order's exact amount. The
transfer carries no memo, so each order gets a unique amount (the price plus a few
thousandths) and a transaction can only pay for one order.

## API

| | |
| --- | --- |
| `POST /api/musical` | `{name, features, history, order?}` → `{id}` or `402` with an order |
| `GET /api/musical/{id}` | `{status, libretto, caption, audio, error}` |
| `GET /api/casts?fid=` | recent casts, proxied so the client needs no FC credentials |
| `GET /audio/...` | the rendered file |

`features` are the same six numbers the live app uses: `valence`, `arousal`,
`motion`, `warmth`, `brightness`, `presence`.
