#!/usr/bin/env python3
"""Zargparse - a tool for generating Zsh completion files."""

import argparse
import os
import re
import runpy
import sys
from typing import Optional

import jinja2

TEMPLATE_FILE = os.path.join(os.path.dirname(os.path.realpath(__file__)),
                             'completion.jinja')

# When True, help text is cut off at the end of its first sentence.
SHORT_HELP = False


class Argument:
    """A positional argument."""
    def __init__(self, name: str, help_text: Optional[str]) -> None:
        self.name = name
        self.help_text = format_help_text(help_text)


def format_help_text(help_text: Optional[str]) -> str:
    """Make help text safe to embed in a single-quoted Zsh string.

    Collapses all whitespace (including newlines) into single spaces,
    optionally truncates at the first sentence, escapes brackets and escapes
    single quotes. Returns an empty string for None.
    """
    if help_text is None:
        return ''
    help_text = ' '.join(help_text.split())
    if SHORT_HELP:
        # A period followed by whitespace or the end of the string ends the
        # first sentence. This leaves things like "e.g." or "v1.2" mid-text
        # alone when they aren't followed by a space.
        help_text = re.split(r'\.(?:\s|$)', help_text, maxsplit=1)[0]
    help_text = help_text.replace("[", r"\[").replace("]", r"\]")
    # Close the quote, add an escaped quote, then reopen it.
    help_text = help_text.replace("'", "'\\''")
    return help_text


class Flag:
    """A command line flag."""
    def __init__(self, options, help_text: Optional[str], has_argument: bool, choices: list) -> None:
        self.options = options
        self.help_text = format_help_text(help_text)
        self.has_argument = has_argument
        self.choices = choices

    @property
    def arg_string(self) -> str:
        """String passed to _arguments function in a Zsh completion file.

        A flag with one option and no arguments:
            '--flag[Description of flag.]'

        The same flag that takes an argument:
            '--flag=[Description of flag.]'

        A flag with multiple options that takes an argument:
            '(--flag -f)'{--flag,-f}'=[Description of flag.]:'
        """
        suffix = ''
        if self.has_argument:
            suffix += '='
        if self.help_text:
            suffix += '[{}]'.format(self.help_text)
        if self.has_argument:
            # This is needed so that completion works for subcommands when a
            # global flag is used.
            suffix += ':'
        if self.choices:
            suffix += '{} :({})'.format(self.options[0], ' '.join([str(c) for c in self.choices]))

        if len(self.options) == 1:
            return "'{}{}'".format(self.options[0], suffix)
        result = "'({})'{{{}}}".format(' '.join(self.options), ','.join(self.options))
        if suffix:
            result += "'{}'".format(suffix)
        return result


class Subcommand:
    """A subcommand of a command line tool."""
    def __init__(self, name: str, help_text: Optional[str]) -> None:
        self.name = name
        self.help_text = format_help_text(help_text)
        self.flags = []
        self.arguments = []


class Tool:
    """A command line tool."""
    def __init__(self, name: str, description: str) -> None:
        self.name = name
        self.description = description
        self.subcommands = []
        self.flags = []
        self.arguments = []

    def print(self):
        print('Tool Name: {}'.format(self.name))
        print('Description: {}'.format(self.description))
        print('Flags:')
        for flag in self.flags:
            print('  {}: {}'.format(flag.options, flag.help_text))
        print('Positional arguments:')
        for arg in self.arguments:
            print('  {}: {}'.format(arg.name, arg.help_text))
        print('Subcommands:')
        for subcommand in self.subcommands:
            print('  {}: {}'.format(subcommand.name, subcommand.help_text))
            for flag in subcommand.flags:
                print('    {}: {}'.format(flag.options, flag.help_text))
            for arg in subcommand.arguments:
                print('    {}: {}'.format(arg.name, arg.help_text))


# pylint: disable=protected-access
# noinspection PyProtectedMember
class ParserAnalyzer:
    """Analyze the ArgumentParser object.

    This collects the data needed for autocompletion.
    """
    def __init__(self, parser: argparse.ArgumentParser) -> None:
        self.parser = parser
        tool_name = self.parser.prog
        description = self.parser.description
        self.tool = Tool(tool_name, description)
        self._analyze_parser()

    def _analyze_parser(self):
        for action in self.parser._actions:
            if action.help == argparse.SUPPRESS:
                continue
            if isinstance(action, argparse._SubParsersAction):
                self._analyze_subparsers(action)
            elif action.option_strings:
                self.tool.flags.append(self._get_flag(action))
            else:
                self.tool.arguments.append(self._get_argument(action))

    def _analyze_subparser(self, subparser: argparse.ArgumentParser,
                           help_text: Optional[str], name: str):
        if help_text == argparse.SUPPRESS:
            return
        subcommand = Subcommand(name, help_text)
        for action in subparser._actions:
            if action.help == argparse.SUPPRESS:
                continue
            if isinstance(action, argparse._SubParsersAction):
                # Nested subparsers are not supported
                pass
            elif action.option_strings:
                subcommand.flags.append(self._get_flag(action))
            else:
                subcommand.arguments.append(self._get_argument(action))
        self.tool.subcommands.append(subcommand)

    @staticmethod
    def _get_argument(action: argparse.Action):
        return Argument(action.dest, action.help)

    @staticmethod
    def _get_flag(action: argparse.Action):
        options = action.option_strings
        help_text = action.help
        if isinstance(action, (argparse._HelpAction,
                               argparse._StoreFalseAction,
                               argparse._StoreTrueAction,
                               argparse._CountAction,
                               argparse._AppendConstAction,
                               argparse._VersionAction,
                               argparse._StoreConstAction)):
            has_argument = False
            choices = []
        else:
            has_argument = True
            choices = action.choices
        return Flag(options, help_text, has_argument, choices)

    def _analyze_subparsers(self, action: argparse._SubParsersAction) -> None:
        # Only commands with help have a pseudo-action. Aliases share a parser.
        help_by_parser = {
            action.choices[choice.dest]: choice.help
            for choice in action._choices_actions
        }
        for name, parser in action.choices.items():
            self._analyze_subparser(parser, help_by_parser.get(parser, ''), name)


def fake_parse_args(parser: argparse.ArgumentParser, _args=None,
                    _namespace=None) -> None:
    """Used to monkey patch ArgumentParser.parse_args."""
    analyzer = ParserAnalyzer(parser)
    with open(TEMPLATE_FILE, encoding='utf-8') as f:
        template = jinja2.Template(f.read(), trim_blocks=True)

    output_file = '_{}'.format(analyzer.tool.name)
    print('Writing completion file to {}'.format(output_file))
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(template.render(tool=analyzer.tool))
    sys.exit(0)


def main(file_path: Optional[str] = None, module: Optional[str] = None,
         short_help: bool = False):
    global SHORT_HELP  # pylint: disable=global-statement
    SHORT_HELP = short_help

    # Monkey patch parse_args in order to inspect the ArgumentParser object
    argparse.ArgumentParser.parse_args = fake_parse_args

    # Run the file or module as __main__ to emulate usage via the command line
    if module is not None:
        runpy.run_module(module, run_name='__main__', alter_sys=True)
    else:
        runpy.run_path(file_path, run_name='__main__')


if __name__ == '__main__':
    _parser = argparse.ArgumentParser(
        description='Zargparse - A Zsh completion file generator')
    _source = _parser.add_mutually_exclusive_group(required=True)
    _source.add_argument('file_path', nargs='?',
                         help='File to generate completion for')
    _source.add_argument('-m', '--module', dest='module',
                         help='Installed module to generate completion for, '
                              'e.g. pwnlib.commandline.main')
    _parser.add_argument('--short-help', action='store_true',
                         help='Truncate help text at the end of its first '
                              'sentence')
    arguments = _parser.parse_args()

    main(arguments.file_path, arguments.module, arguments.short_help)
