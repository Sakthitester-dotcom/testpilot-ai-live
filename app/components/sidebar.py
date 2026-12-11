from nicegui import ui, app
from app.components.copilot import render_copilot


def render_sidebar(user, active_page: str):
    dark_mode = ui.dark_mode(
        value=app.storage.user.get('theme', 'light') == 'dark'
    )

    def toggle_theme():
        dark_mode.toggle()
        app.storage.user['theme'] = (
            'dark' if dark_mode.value else 'light'
        )

    def logout():
        app.storage.user.clear()
        ui.navigate.to('/')

    with ui.column().classes('tp-sidebar tp-sidebar-compact items-center gap-3'):
        with ui.row().classes('tp-sidebar-header no-wrap items-center'):
            ui.button(icon='menu').props('flat round dense text-color=white').classes(
                'tp-menu-btn'
            ).on('click', js_handler='() => window.tpToggleSidebar && window.tpToggleSidebar()').tooltip(
                'Expand / collapse menu'
            )


        ui.label('TESTPILOT AI').classes('tp-sidebar-caption tp-brand-caption')

        navigation = [
            ('dashboard', 'Dashboard', '/dashboard'),
            ('folder', 'Projects', '/projects'),
            ('psychology', 'AI Test Lab', '/ai-test-lab'),
            ('image_search', 'Screenshot Testing', '/screenshot-testing'),
            ('language', 'Browser Lab', '/browser-lab'),
            ('api', 'API Lab', '/api-lab'),
            ('bug_report', 'Defects', '/defects'),
        ]

        for icon, label, route in navigation:
            button = ui.button(label, icon=icon).props('flat text-color=white').classes(
                'tp-nav-item tp-nav-icon tp-nav-active' if active_page == label
                else 'tp-nav-item tp-nav-icon'
            )
            button.tooltip(label)
            if route:
                button.on_click(lambda path=route: ui.navigate.to(path))

        with ui.column().classes('tp-sidebar-footer items-center gap-3'):

            ui.button(
                'Theme',
                icon='contrast',
                on_click=toggle_theme,
            ).props('flat text-color=white').classes('tp-nav-item tp-nav-icon tp-theme-toggle').tooltip(
                'Switch between dark and light theme'
            )

            ui.button(
                'Logout',
                icon='logout',
                on_click=logout,
            ).props('flat text-color=white').classes('tp-nav-item tp-nav-icon tp-logout').tooltip(
                f"Logout ({user.get('email', 'account')})"
            )

    render_copilot(active_page)

    ui.run_javascript("""
    (() => {
        const COLLAPSED = 76;
        const EXPANDED = 250;

        const apply = (expanded) => {
            const sidebar = document.querySelector('.tp-sidebar');
            if (!sidebar) return;
            sidebar.style.setProperty('--tp-sidebar-width', (expanded ? EXPANDED : COLLAPSED) + 'px');
            sidebar.classList.toggle('is-expanded', expanded);
        };

        window.tpToggleSidebar = () => {
            const sidebar = document.querySelector('.tp-sidebar');
            if (!sidebar) return;
            const expanded = !sidebar.classList.contains('is-expanded');
            apply(expanded);
            try { localStorage.setItem('tp-sidebar-expanded', expanded ? '1' : '0'); } catch (e) {}
        };

        let saved = false;
        try { saved = localStorage.getItem('tp-sidebar-expanded') === '1'; } catch (e) {}
        requestAnimationFrame(() => apply(saved));
    })();
    """)
