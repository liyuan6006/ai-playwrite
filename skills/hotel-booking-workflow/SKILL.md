---
name: hotel-booking-workflow
description: Complete the local hotel reservation form with Playwright using the recorded guest, stay, room, and request details, then leave the browser open for inspection. Use when Codex needs to run or reproduce this project's hotel booking workflow at localhost:5173.
---

# Run the hotel booking workflow

Use the visible Playwright browser and follow this workflow in order:

```ts
import { test, expect } from '@playwright/test';

test('book a hotel room', async ({ page }) => {
  await page.goto('http://localhost:5173/');
  await page.getByRole('textbox', { name: 'Full name' }).fill('Yuan Li');
  await page.getByRole('textbox', { name: 'Email' }).fill('liyuan6006@gmail.com');
  await page.getByRole('textbox', { name: 'Phone' }).fill('4808286987');
  await page.getByLabel('HotelGrand PlazaCity Center').selectOption('City Center Inn');
  await page.getByRole('textbox', { name: 'Check-in' }).fill('2026-05-04');
  await page.getByRole('textbox', { name: 'Check-out' }).fill('2026-05-09');
  await page.getByLabel('Room typeSingleDoubleSuite').selectOption('Suite');
  await page.getByRole('spinbutton', { name: 'Guests' }).fill('4');
  await page.getByRole('textbox', { name: 'Special requests' }).fill('non smoking');
  await page.getByRole('button', { name: 'Book now' }).click();
  await page.getByRole('button', { name: 'Close' }).click();
  await page.pause();
});
```

Treat the code as the authoritative sequence and values. Ignore redundant recorder gestures such as repeated clicks and `CapsLock` presses. If a locator differs slightly from the current accessibility snapshot, use the equivalent accessible control without changing the submitted values.

After closing the confirmation, leave the browser open so the user can inspect it. Do not submit another booking or modify unrelated data.
