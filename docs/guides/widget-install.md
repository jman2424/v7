# Install the website chat

These steps are for a business owner who can sign in to the website builder.
You do not need to write code. Copy the snippet from **Website widget** or
**Implementation** in the V7 console after you approve the exact website address.

Public versions of these guides:

- [Install overview](/guides/install-website-chat)
- [WordPress](/guides/install-wordpress)
- [Shopify](/guides/install-shopify)
- [Wix](/guides/install-wix)
- [Squarespace](/guides/install-squarespace)

## Before you paste anything

1. Sign in to the V7 console and open **Website widget**.
2. Save the exact published website address, including `https` and `www` if
   customers use that form. Addresses with and without `www` are different.
3. Copy the floating chat script. The code contains a public company identifier,
   never an API key.
4. If your website plan cannot run custom scripts, copy the direct chat link
   instead and add it as a normal button.

## WordPress

1. Open the WordPress dashboard for the live site.
2. Use the site-wide header or footer code tool, or ask the person who manages
   the theme to add the script once in the footer.
3. WordPress.com needs a plugin-enabled plan for JavaScript. If the plan strips
   the code, use the direct chat link.
4. Publish, then open the live site on a phone and send a test message.

## Shopify

1. In Shopify admin, open **Online Store → Themes**.
2. Duplicate the current theme before editing code.
3. Open **Edit code**, then `layout/theme.liquid`.
4. Paste the floating script once, just before the closing `</body>` tag, and save.
5. Preview, publish, and test the storefront. Checkout pages do not use this
   theme file.

## Wix

1. In the Wix dashboard, open **Settings → Custom Code**.
2. Add the floating script to all pages, placed at **Body – end**.
3. Custom code depends on the Wix plan and site setup. If it is unavailable, add
   a button that opens the direct chat link.
4. Publish and test the live site, not only the editor preview.

## Squarespace

1. Open **Website → Pages → Custom Code → Code Injection**.
2. Paste the floating script in the **Footer** field and save.
3. Code Injection depends on the Squarespace plan. If it is unavailable, add a
   button that opens the direct chat link.
4. Open the published site outside the editor and send a test message.

## After installation

Open the live website, start a chat, and confirm the conversation appears in
**Conversations**. If the chat does not appear, check the approved website
address, republish the site, and use the Implementation troubleshooting steps.
