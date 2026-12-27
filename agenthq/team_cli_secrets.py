"""Quiet parsers and explicit, non-echoed local team credential input.

Never consume bearer/registration tokens from argument vectors or environment
variables. Interactive mode requires a usable terminal; getpass fallbacks that
might echo input are denied. Process automation opts in to a bounded private
stdin pipe and passes one exact token per line.
"""
import argparse
import getpass
import os
import re
import sys
import stat
import warnings

_REGISTRATION=re.compile(r'[a-f0-9]{32}\Z')
_CREDENTIAL=re.compile(r'hqa_[A-Za-z0-9_-]{43}\Z')


class QuietParser(argparse.ArgumentParser):
    def __init__(self,*args,**kw):
        kw['allow_abbrev']=False
        super().__init__(*args,**kw)

    def error(self,message):
        # argparse's default error can echo a typo containing a secret.
        self.exit(2,'Invalid arguments; use --help.\n')


def add_input_option(parser):
    parser.add_argument('--secrets-stdin',action='store_true',
                        help='read project token then team credential(s), one exact line each, through private stdin pipe')


def read(*,pipe=False,reviewer=False):
    terminal=sys.stdin.isatty()
    if pipe is True:
        if terminal or not stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode):
            raise ValueError('private stdin input requires a non-terminal pipe')
    elif not terminal:
        raise ValueError('interactive terminal required; explicitly opt into private stdin pipe')

    def token(prompt,pattern):
        if pipe:
            line=sys.stdin.readline(97)
            if not line.endswith('\n'):
                raise ValueError('incomplete private input')
            value=line.rstrip('\r\n')
        else:
            # Do not let getpass fall back to echoing even if a tty is detached
            # or no longer usable between isatty and the prompt.
            with warnings.catch_warnings():
                warnings.simplefilter('error',getpass.GetPassWarning)
                value=getpass.getpass(prompt)
        if not pattern.fullmatch(value):
            raise ValueError('invalid private input')
        return value

    try:
        registration=token('Project registration token: ',_REGISTRATION)
        operator=token('Team operator credential: ',_CREDENTIAL)
        if reviewer:
            return registration,operator,token('Independent reviewer credential: ',_CREDENTIAL)
        return registration,operator
    except (getpass.GetPassWarning,EOFError,OSError,KeyboardInterrupt,UnicodeError):
        raise ValueError('private input unavailable') from None
