(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-mail';
    const emailInput = document.createElement('input');
    emailInput.placeholder = 'Email alias (e.g., work)';
    const rowEmail = document.createElement('div');
    rowEmail.className = 'row';
    const emailSetup = document.createElement('button');
    emailSetup.textContent = 'Setup email';
    const emailInbox = document.createElement('button');
    emailInbox.textContent = 'Inbox';
    rowEmail.appendChild(emailSetup);
    rowEmail.appendChild(emailInbox);
    const calInput = document.createElement('input');
    calInput.placeholder = 'Calendar alias (e.g., personal)';
    const rowCal = document.createElement('div');
    rowCal.className = 'row';
    const calSetup = document.createElement('button');
    calSetup.textContent = 'Setup calendar';
    const calToday = document.createElement('button');
    calToday.textContent = 'Today';
    rowCal.appendChild(calSetup);
    rowCal.appendChild(calToday);
    root.appendChild(emailInput);
    root.appendChild(rowEmail);
    root.appendChild(calInput);
    root.appendChild(rowCal);

    emailSetup.addEventListener('click', () => {
      const alias = emailInput.value.trim() || 'default';
      window.Starky?.runPrompt?.(`/email setup ${alias}`, { controller: 'hummingbird' });
    });
    emailInbox.addEventListener('click', () => {
      const alias = emailInput.value.trim() || '';
      window.Starky?.runPrompt?.(`/email inbox ${alias}`.trim(), { controller: 'hummingbird' });
    });
    calSetup.addEventListener('click', () => {
      const alias = calInput.value.trim() || 'default';
      window.Starky?.runPrompt?.(`/calendar setup ${alias}`, { controller: 'hummingbird' });
    });
    calToday.addEventListener('click', () => {
      const alias = calInput.value.trim() || '';
      window.Starky?.runPrompt?.(`/calendar today ${alias}`.trim(), { controller: 'hummingbird' });
    });
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_email_calendar',
      name: 'Starky Mail & Calendar',
      onLoad: () => window.Starky.addPanel('Mail & Calendar', panel()),
    });
  }
})();
