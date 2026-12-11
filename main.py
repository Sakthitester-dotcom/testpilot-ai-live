import os
import os

from nicegui import ui, app
from pathlib import Path
from app.database import init_db
from app.auth import register_user, login_user

init_db()
from app.pages.dashboard import dashboard
from app.pages.ai_test_lab import ai_test_lab
from app.pages.screenshot_testing import screenshot_testing
from app.pages import defects  # noqa: F401
from app.pages import browser_lab  # noqa: F401  (registers /browser-lab)
from app.pages import projects  # noqa: F401  (registers /projects)
from app.pages import api_lab  # noqa: F401  (registers /api-lab and /mock-api)
from db import init_db as init_memory_db
from sql_console import register_sql_console
from sync import register_sync_page
ui.add_css(Path("app/static/theme.css").read_text(), shared=True)






@ui.page('/')
def login_page():
    

    if app.storage.user.get('user'):
        ui.navigate.to('/dashboard')
        return

    with ui.column().classes('w-full min-h-screen items-center justify-center p-4'):
        ui.label('🚀 TESTPILOT AI').classes(
            'text-4xl font-bold tp-accent-text auth-logo text-center w-full'
        )
        ui.label('Your AI-powered QA mission control').classes(
            'text-grey-5 text-lg mb-6 auth-subtitle text-center w-full'
        )

        with ui.card().classes('auth-card p-8'):
            ui.label('Welcome back').classes('text-2xl font-bold')
            ui.label('Sign in to continue').classes('text-grey-5')

            email = ui.input('Email address').classes('w-full')
            password = ui.input(
                'Password',
                password=True,
                password_toggle_button=True,
            ).classes('w-full')

            message = ui.label('').classes('text-red-400')

            def login():
                user = login_user(email.value or '', password.value or '')

                if not user:
                    message.set_text('Invalid email or password.')
                    return

                app.storage.user['user'] = user
                ui.navigate.to('/dashboard')

            ui.button('Sign In', on_click=login).classes(
                'w-full mt-4'
            )

            ui.separator().classes('my-3')
            ui.label("Don't have an account?").classes('text-grey-5')

            ui.link('Create an account', '/register').classes(
                'tp-accent-text'
            )


@ui.page('/register')
def register_page():
    if app.storage.user.get('user'):
        ui.navigate.to('/dashboard')
        return

    with ui.column().classes('w-full min-h-screen items-center justify-center p-4'):
        ui.label('🚀 TESTPILOT AI').classes(
            'text-4xl font-bold tp-accent-text auth-logo text-center w-full'
        )

        with ui.card().classes('auth-card p-8'):
            ui.label('Create your account').classes('text-2xl font-bold')

            email = ui.input('Email address').classes('w-full')
            password = ui.input(
                'Password (minimum 8 characters)',
                password=True,
                password_toggle_button=True,
            ).classes('w-full')

            invite = ui.input('Invite code').classes('w-full')

            message = ui.label('').classes('text-red-400')

            def register():
                success, result = register_user(
                    email.value or '',
                    password.value or '',
                    invite.value or '',
                )

                if success:
                    message.classes(replace='text-green-400')
                    message.set_text(
                        'Account created! You can now sign in.'
                    )
                else:
                    message.set_text(result)

            ui.button('Create Account', on_click=register).classes(
                'w-full mt-4'
            )

            ui.link('Back to Sign In', '/').classes(
                'tp-accent-text mt-3'
            )
init_memory_db()
register_sql_console('/sql')
register_sync_page('/sync')

ui.run(
    title='TestPilot AI',
    port=int(os.environ.get('PORT', 8080)),
    show=False,
    reload=False,
    storage_secret=os.environ.get('STORAGE_SECRET', 'local-dev-secret'),
)

