# Set up DoseHearth for your family

This guide walks you through setting up DoseHearth on one Windows PC that stays switched on at home, with Android phones for everyone else. It also shows how to reach the same server when you are away from home.

!!! warning "Pre-alpha software: test data only"
    DoseHearth is pre-alpha administrative software. It is **not medical advice** and it is **not yet ready for real medication records**. Use made-up names and medicines while you try it out. Keep following your prescriber's and pharmacist's instructions for every medicine.

## What you need

- A Windows PC (64-bit) that stays on, plugged in and connected to your home Wi-Fi. This is the **server**.
- Your home Wi-Fi network and its password.
- An Android phone for each person who will use the app.
- About 30 minutes for the first setup.
- Optional, for use away from home: a free [Tailscale](https://tailscale.com) account.

## Part 1: Install DoseHearth on the Windows PC

1. Go to the [Downloads](downloads.md) page and download the Windows installer. Its name looks like `DoseHearth-Server-<version>-windows-x64...msi`.
2. Run the `.msi` file and follow the prompts.
3. On the last page, leave **Open DoseHearth now** ticked, then click **Finish**.
4. A small note from the tray icon says DoseHearth is starting. Your browser opens DoseHearth by itself as soon as the server is ready — the first start can take up to a minute.
5. Later, open it any time from the Start menu (**DoseHearth Server**) or by double-clicking the tray icon. The address on the PC itself is **http://127.0.0.1:8765**.

!!! note "Windows may show a warning"
    Early installers are not yet signed, so Windows SmartScreen may warn you. Only continue if you downloaded the file from the Downloads page. Compare its checksum with the `SHA256SUMS` file on the same release page if you are unsure.

## Part 2: Create your household

1. In the browser, the setup wizard asks you to create the household.
2. The account you create first is the **manager** account. Choose a strong password and store it somewhere safe.
3. Add everyone else from **People and security**. Give each family member their own account so their records stay separate.

!!! tip "One account per person"
    Each person signs in with their own account. A manager can see the whole household. Everyone else sees only what they have been allowed to see.

## Part 3: Let phones reach the PC at home

1. Make your home Wi-Fi a **Private** network. Go to **Settings → Network & internet → Wi-Fi**, select your network, and set **Network profile type** to **Private network**.
2. DoseHearth already listens for phones and adds Windows Firewall rules for itself that allow only **Private** networks and **Tailscale** addresses. There is nothing else to switch on.
3. Do **not** set up port forwarding for 8765 on your router. DoseHearth is meant for your home network and Tailscale, not the public internet.

## Part 4: Find the PC's home address

1. Look for the **DoseHearth Server** icon in the notification area, next to the clock. If you cannot see it, click the **^** arrow (**Show hidden icons**).
2. Right-click the icon and hover over **Phone addresses**.
3. Find the entry for your Wi-Fi, for example `http://192.168.1.20:8765   (Wi-Fi)`. Click it to copy the full address — that is exactly what goes into the phone app.

!!! tip "Keep the address steady"
    Home routers sometimes give the PC a new address. Ask your router's settings page for a **DHCP reservation** for the PC so its address never changes. Alternatively, use the Tailscale address everywhere (see Part 6).

## Part 5: Install the app on each Android phone

1. On the phone, download the `.apk` file from the [Downloads](downloads.md) page.
2. Allow your browser or file manager to install apps. Go to **Settings → Apps → Special app access → Install unknown apps** (the exact menu name varies by phone), choose the app you downloaded with, and turn on **Allow**.
3. Open the downloaded `.apk` and tap **Install**. Afterwards, you may turn the setting off again.
4. Open **DoseHearth**. In the **Server** field, type the address from Part 4.
5. The app will ask you to approve an insecure HTTP connection. This is expected on a home network, so approve it for this server.
6. Sign in with your own account.

!!! info "Approval is per address"
    The app remembers your approval for that exact server address only. If you later use the Tailscale address, the app will ask again. Approve it then too.

## Part 6: Use DoseHearth away from home (Tailscale)

Tailscale creates a private, encrypted network between your devices. Your router does not need any changes.

1. Create a free Tailscale account at [tailscale.com](https://tailscale.com).
2. Install Tailscale on the Windows PC and sign in.
3. Install Tailscale on each phone (from the Play Store) and sign in to the **same** Tailscale account. Alternatively, share the PC with each family member's Tailscale account from the Tailscale admin console.
4. Find the PC's Tailscale address. Either:
    - right-click the DoseHearth tray icon, hover over **Phone addresses**, and click the entry marked **Tailscale (works away from home)**; or
    - open the Tailscale app on the PC and copy the address shown for it (it looks like `100.101.102.103`), then add `http://` at the start and `:8765` at the end.
5. Use this address in the phone app's **Server** field:

    ```text
    http://100.101.102.103:8765
    ```

    A Tailscale name such as `http://my-pc.tailnet-name.ts.net:8765` also works.
6. Turn Tailscale on in the phone's Tailscale app before you open DoseHearth. Approve the insecure HTTP prompt for this address.

!!! success "Encrypted even though the address starts with http"
    Tailscale encrypts all traffic between your devices, so the connection is protected even though the address says `http://`. Never use this address for a server on the open internet.

!!! tip "One address everywhere"
    If you use the Tailscale address on every phone, the same address works at home too, as long as Tailscale is on. This avoids worrying about the home address changing.

## Troubleshooting

**The browser says the page can't be reached.**
Right-click the tray icon and choose **Open DoseHearth**. It waits for the server and opens the browser when it is ready. If the server does not answer within two minutes it tells you why and offers to open the logs. If the server is stopped it offers to start it.

**The tray menu says `Server: Stopped`.**
Right-click the tray icon and choose **Restart server**. Windows will ask for permission. Click **Yes**.

**I need to read the logs.**
Right-click the tray icon and choose **View logs**. This opens the logs folder. Open `server.log` inside it. The full path is:

```text
C:\ProgramData\DoseHearth\logs\server.log
```

**A phone cannot connect. Check these in order:**

1. Is the PC switched on, and does the tray menu say `Server: running`?
2. At home, is the phone on the **same Wi-Fi** as the PC? A phone on mobile data cannot reach your home address. Use the Tailscale address instead.
3. Is the home Wi-Fi set to **Private network** (Part 3)?
4. Is Tailscale turned on, on both the PC and the phone, when you are away from home?
5. Does the address start with `http://`, end with `:8765`, and match the number in the tray menu? If the PC's address has changed, copy it again.
6. Does **Phone addresses** say *Phones cannot connect*? Then someone set the server to this-PC-only. Choose **Network settings…**, set the listen policy to **All interfaces**, click **Save**, and approve the Windows permission prompt. This restarts the server.

!!! note "Closing the tray icon does not stop the server"
    The DoseHearth service keeps running after you quit the tray controller. To check it, open the browser to http://127.0.0.1:8765 on the PC.

## Keep your household safe

- Turn on BitLocker or device encryption for the PC, and keep Windows updated.
- Keep the PC's Private network setting for home. Never open port 8765 on your router.
- Set up backups as the manager under **Settings → Backup & recovery**. Store the recovery passphrase outside the PC.
- Use strong, unique passwords, and remove accounts for people who no longer live in the household.
- Remember that DoseHearth does not give medical advice. Always check medicine decisions with your prescriber or pharmacist.
